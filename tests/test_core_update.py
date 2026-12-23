# SPDX-License-Identifier: GPL-3.0-or-later
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import nd_api as api
import nd_backup
import nd_core_update as core
import nd_maintenance
import nd_mcp
import nd_service_contract as contract
from nd_service import Blocked


class Contract(unittest.TestCase):
    def test_git_owner_mismatch_is_redacted(self):
        failed=subprocess.CompletedProcess(["git"],128,b"",b"fatal: detected dubious ownership in repository at private-path")
        with patch.object(core.subprocess,"run",return_value=failed):
            with self.assertRaisesRegex(Blocked,"^git_ownership_mismatch$"):
                core.run(["git"],Path.cwd(),"git_failed")
        self.assertIn("git_ownership_mismatch",nd_maintenance.GUIDANCE)

    def test_no_open_input(self):
        for op,body in [('update_check',{}),('update_plan',{'mode':'core'}),('update_apply',{'plan_id':api.uid()})]:
            self.assertTrue(contract.valid(op,body))
            self.assertTrue(nd_mcp.validate(op,dict(body,request_id=api.uid())))
            for field in ('url','source','shell','command','tag','repository','path','args','force'):
                self.assertFalse(contract.valid(op,dict(body,**{field:'x'})))
        for mode in ('node_update','--force','core; git pull',True):
            self.assertFalse(contract.valid('update_plan',dict(mode=mode)))
        self.assertFalse(contract.valid('update_apply',dict(mode='core')))
        self.assertFalse(contract.valid('update_plan',dict(plan_id=api.uid())))

    def test_stable_only(self):
        refs=core.stable_refs('a'*40+'\trefs/tags/v1.0.0\n'+'b'*40+'\trefs/tags/v1.0.0^{}\n'
                              +'c'*40+'\trefs/tags/v2.0.0-rc.1\n'+'d'*40+'\trefs/tags/nightly')
        self.assertEqual(refs,{'v1.0.0':'b'*40})
        self.assertGreater(core.number("v0.10.1"),core.number("v0.9.99"))

    def test_reject_requirement_sources(self):
        for line in ('-r other.txt','-e .','--extra-index-url https://example.org','git+https://example.org',
                     'dep @ https://example.org','../lib','foo&&echo'):
            with self.assertRaisesRegex(Blocked,'unsupported_requirements'):
                core.requirements(line)
        self.assertEqual(core.requirements("torch\nx>=1.0,<3 # note"),{"torch","x>=1.0,<3"})

    def test_pip_is_constrained(self):
        with tempfile.TemporaryDirectory() as d,patch.object(core,'run') as run:
            p=Path(d)
            core.install(p/'python.exe',p,{'a==1'},{'pins':{'torch':'2.0+cu120'}},p)
            args=run.call_args.args[0]
            self.assertIn('--only-binary=:all:',args)
            self.assertEqual((p/'gpu.txt').read_text(),'torch==2.0+cu120\n')
            self.assertNotIn('--upgrade',args)

    def test_old_api_no_update_tools(self):
        b=nd_mcp.Bridge('x-'+'1'*32)
        info=dict(build_id='a',instance_id='b',client_id='1'*32,api_version='1.9.0',
                  permissions={k:'allow' for k in api.SCOPES})
        with patch('nd_mcp.load',return_value={'build':'a'}),patch('nd_mcp.get',return_value=info):
            self.assertEqual(len(b.tools()),53)
            with self.assertRaisesRegex(nd_mcp.Failure,'incompatible_api'):
                b.call('launcher_update_check',{'request_id':api.uid()})


@unittest.skipUnless(shutil.which('git'),'Git required')
class Update(unittest.TestCase):
    def git(self,*args):
        # Isolate the fixture from command-line overrides left by other suites.
        clean={k:v for k,v in os.environ.items() if not k.upper().startswith("GIT_")}
        p=subprocess.run([shutil.which("git"),'-c','core.hooksPath='+str(self.root/'empty'),
            '-c','user.name=Fixture','-c','user.email=test@example.invalid',*args],
            cwd=self.repo,env=clean,capture_output=True,encoding="utf8",errors="replace")
        if p.returncode and args[0]=="init":
            self.fail(p.stderr)
        p.check_returncode()
        return p.stdout.strip()

    def write(self,name,data):
        p=self.root/name
        p.parent.mkdir(exist_ok=True,parents=True)
        p.write_text(data,encoding='utf8')
        return p

    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root=Path(d.name).resolve()
        self.repo=self.root/'ComfyUI'
        self.repo.mkdir()
        self.git('init','--quiet')
        self.git('remote','add','origin',core.SOURCE)
        self.write('ComfyUI/.gitignore','/models/\n/user/\n/custom_nodes/\n')
        self.write('ComfyUI/input/example.png','stock')
        self.refs={}
        for n in (1,2):
            tag='v1.0.'+str(n)
            self.write('ComfyUI/comfyui_version.py','__version__ = "'+tag[1:]+'"\n')
            self.write('ComfyUI/requirements.txt','torch\nlib=='+str(n)+'\n')
            self.git('add','.')
            self.git('commit','-qm',tag)
            self.refs[tag]=self.git('rev-parse','HEAD')
        self.git('checkout','--detach',self.refs['v1.0.1'])
        self.model=self.write('ComfyUI/models/asset','model')
        self.graph=self.write('ComfyUI/user/workflow.json','graph')
        self.local=self.write('ComfyUI/input/example.png','custom')
        self.n=self.write('ComfyUI/custom_nodes/Test/__init__.py','node')
        self.write('python_embeded/python.exe','fixture')
        self.lib=self.write('python_embeded/Lib/example','before')
        self.cfg={'git':shutil.which('git'),'keep':1}
        self.store=nd_backup.default_store(self.root)
        self.snap=api.Snapshot(api.Target(api.build_id(self.root),api.uid()),"test",root=self.root)
        self.hub=api.Hub(self.root/'Launcher',self.snap)
        self.addCleanup(self.hub.close)
        self.hub.set_online(True)
        self.modes={k:'allow' for k in api.SCOPES}
        self.client,self.key=self.hub.create("Test",self.modes)
        self.releases=self.replace(core.Repo,'releases',self.refs)
        self.gpu=self.replace(core,'gpu',dict(available=True,pins={'torch':'2'}))
        self.install=self.replace(core,'install',None)
        self.verify=self.replace(core,'verify',dict(pip_check='ok'))

    def replace(self,obj,name,result):
        p=patch.object(obj,name,return_value=result)
        self.addCleanup(p.stop)
        return p.start()

    def submit(self,op,args,rid,key=None):
        return self.hub.request(key or self.key,rid,self.snap.target,op,args)[1]

    def finish(self,op,args,state,rid=None):
        rid=rid or api.uid()
        self.assertEqual(self.submit(op,args,rid)['state'],'queued')
        task=self.hub.service.active[self.client,rid]
        nd_maintenance.run(task,self.cfg)
        with self.hub.lock,self.hub.db:
            self.hub.service.finish(task)
        r=self.submit(op,args,rid)
        self.assertEqual(r['state'],state,r)
        self.assertEqual(self.submit(op,args,rid),r)
        return r

    def plan(self,mode='core'):
        return dict(plan_id=self.finish('update_plan',dict(mode=mode),'planned')['plan_id'])

    def test_check_and_preview(self):
        r=self.finish('update_check',{},'completed')['diagnostics']
        self.assertEqual((r['current_tag'],r['target_tag']),('v1.0.1','v1.0.2'))
        self.assertEqual(r['requirements_added'],['lib==2'])
        self.assertEqual(r['requirements_removed'],['lib==1'])
        self.assertEqual(r['local_changes'],1)
        self.assertNotIn(str(self.root),json.dumps(r))
        self.plan()
        self.gpu.assert_not_called()
        self.assertFalse(self.store.exists())

    def test_apply_once_isolated(self):
        args=self.plan()
        _,key=self.hub.create('Other',self.modes)
        with self.assertRaisesRegex(api.ApiError,'plan_expired'):
            self.submit('update_apply',args,api.uid(),key)
        answer=self.finish('update_apply',args,'completed')
        with self.assertRaisesRegex(api.ApiError,'plan_expired'):
            self.submit('update_apply',args,api.uid())
        self.assertEqual(self.git('rev-parse','HEAD'),self.refs['v1.0.2'])
        self.assertEqual([f.read_text() for f in [self.model,self.graph,self.local,self.n]],['model','graph','custom','node'])
        self.install.assert_not_called()
        point=nd_backup.load_point(self.store,answer['point'])
        self.assertTrue(nd_backup.complete(point))
        self.assertEqual(set(point['files']),set(nd_backup.AREAS))
        self.assertFalse(any(p.endswith('.lock') for p in point['files']['comfy']))
        result=self.finish('update_plan',dict(mode='core'),'completed')
        self.assertEqual(result['reason'],'already_current')
        self.assertFalse(result['update_available'])
        self.assertNotIn('plan_id',result)

    def test_dependencies_only(self):
        self.finish('update_apply',self.plan('dependencies'),'completed')
        self.assertEqual(self.git('rev-parse','HEAD'),self.refs['v1.0.1'])
        self.install.assert_called_once()

    def test_approval_and_permissions(self):
        self.hub.change(self.client,'permissions',modes={**self.modes,'update.apply':'ask','update.check':'deny'})
        with self.assertRaisesRegex(api.ApiError,'forbidden'):
            self.submit('update_check',{},api.uid())
        args=self.plan()
        rid=api.uid()
        with self.assertRaisesRegex(api.ApiError,'approval_required'):
            self.submit('update_apply',args,rid)
        self.hub.decide(self.client,rid,True)
        self.finish('update_apply',args,'completed',rid)

    def test_stale(self):
        args=self.plan()
        self.write('ComfyUI/changed','late')
        self.assertEqual(self.finish('update_apply',args,'failed')['reason'],'plan_changed')
        self.assertFalse(self.store.exists())

    def test_busy_git(self):
        args=self.plan()
        lock=self.write('ComfyUI/.git/index.lock','other')
        self.assertEqual(self.finish('update_apply',args,'failed')['reason'],'git_busy')
        self.assertEqual(lock.read_text(),'other')

    def test_insufficient_disk(self):
        args=self.plan()
        with patch('nd_core_update.shutil.disk_usage',return_value=shutil._ntuple_diskusage(1,1,0)):
            self.assertEqual(self.finish('update_apply',args,'failed')['reason'],'insufficient_space')
        self.assertFalse(self.store.exists())

    def test_local_core_edits(self):
        self.write('ComfyUI/requirements.txt','torch\n')
        self.assertEqual(self.finish('update_plan',dict(mode='core'),'failed')['reason'],'local_core_changes')

    def test_bad_origin(self):
        self.git('remote','set-url','origin','https://example.org/other')
        self.assertEqual(self.finish('update_check',{},'failed')['reason'],'untrusted_source')
        self.releases.assert_not_called()

    def test_server_active(self):
        args=self.plan()
        with patch('nd_core_update.ensure_stopped',side_effect=ValueError):
            self.assertEqual(self.finish('update_apply',args,'failed')['reason'],'server_running')

    def test_partial_point(self):
        with patch.object(nd_backup,'complete',return_value=False):
            self.assertEqual(self.finish('update_apply',self.plan(),'failed')['reason'],'partial')
        self.assertEqual(self.git('rev-parse','HEAD'),self.refs['v1.0.1'])

    def test_network_failure(self):
        args=self.plan()
        self.releases.side_effect=Blocked('source_unavailable')
        self.assertEqual(self.finish('update_apply',args,'failed')['reason'],'source_unavailable')
        self.assertFalse(self.store.exists())

    def test_failed_install_restores_git_python(self):
        def fail(*args):
            self.lib.write_text('failed')
            self.write('python_embeded/extra','new')
            raise Blocked('dependency_install_failed')
        self.install.side_effect=fail
        r=self.finish('update_apply',self.plan('core_dependencies'),'failed')
        self.assertEqual((r['reason'],r['recovery']),('dependency_install_failed','restored'),r)
        self.assertEqual(self.lib.read_text(),'before')
        self.assertFalse((self.root/'python_embeded/extra').exists())
        self.assertEqual(self.git('rev-parse','HEAD'),self.refs['v1.0.1'])

    def test_failed_verification(self):
        self.verify.side_effect=Blocked('gpu_changed')
        r=self.finish('update_apply',self.plan(),'failed')
        self.assertEqual((r['reason'],r['recovery']),('gpu_changed','restored'))
        self.assertEqual(self.git('rev-parse','HEAD'),self.refs['v1.0.1'])

    def test_rollback_failure_visible(self):
        self.verify.side_effect=Blocked('pip_check_failed')
        with patch.object(nd_backup,'restore',side_effect=OSError):
            r=self.finish('update_apply',self.plan(),'failed')
        self.assertEqual(r['recovery'],'manual_restore_required')
        self.assertTrue(nd_backup.load_point(self.store,r['point']))


    def test_interruption_keeps_point_and_request_id(self):
        args=self.plan()
        rid=api.uid()
        self.submit('update_apply',args,rid)
        task=self.hub.service.active[self.client,rid]
        task.record_point(task,"20261222-010101-abcdef")
        self.hub.set_online(False)
        self.hub.set_online(True)
        receipt=self.submit('update_apply',args,rid)
        self.assertEqual(receipt['state'],'interrupted')
        self.assertEqual(receipt['point'],'20261222-010101-abcdef')
        with self.assertRaisesRegex(api.ApiError,'plan_expired'):
            self.submit('update_apply',args,api.uid())

    def test_git_barrier_includes_node_repositories(self):
        child=self.n.parent/'.git'
        child.mkdir()
        with core.git_barrier(self.root):
            self.assertTrue((child/'index.lock').exists())
            self.assertTrue((self.repo/'.git/HEAD.lock').exists())
            with self.assertRaises(subprocess.CalledProcessError):
                self.git('add','input/example.png')
        self.assertFalse((child/'index.lock').exists())
        self.assertFalse((self.repo/'.git/HEAD.lock').exists())

    def test_expired_and_conflicting_ids(self):
        rid=api.uid()
        r=self.finish('update_plan',dict(mode='core'),'planned',rid)
        with self.assertRaisesRegex(api.ApiError,'request_conflict'):
            self.submit('update_plan',dict(mode='dependencies'),rid)
        with patch('nd_service.time.time',return_value=r['expires_at']+5):
            with self.assertRaisesRegex(api.ApiError,'plan_expired'):
                self.submit('update_apply',dict(plan_id=r['plan_id']),api.uid())

    def test_change_during_point(self):
        actual=nd_backup._create
        def changed(*args,**kwargs):
            result=actual(*args,**kwargs)
            self.write('ComfyUI/late.txt','late')
            return result
        with patch.object(nd_backup,'_create',side_effect=changed):
            r=self.finish('update_apply',self.plan(),'failed')
        self.assertEqual(r['reason'],'plan_changed')
        self.assertEqual(self.git('rev-parse','HEAD'),self.refs['v1.0.1'])

    def test_auth_is_not_transferable(self):
        args=self.plan()
        self.hub.change(self.client,'permissions',self.modes)
        with self.assertRaisesRegex(api.ApiError,'plan_expired'):
            self.submit('update_apply',args,api.uid())


    def test_permission_dialog_descriptions(self):
        from nd_service_qt import describe_plan,update_mode
        from nd_i18n import TRANSLATIONS
        planned=self.finish('update_plan',dict(mode='core'),'planned')['plan']
        for lang in ('ru','en','zh'):
            table=TRANSLATIONS.get(lang,{})
            def tr(key):
                if lang!='ru' and key not in table:
                    self.fail(key)
                return table.get(key,key)
            text=describe_plan(tr,planned)
            for value in ('v1.0.1','v1.0.2','lib==2',self.refs['v1.0.2'],core.SOURCE):
                self.assertIn(value,text)
            self.assertIn(update_mode(tr,'core'),text)
            for op in contract.UPDATES:
                self.assertTrue(tr(contract.LABELS[op]))
            for mode in contract.FIELDS['update_plan']['mode']['enum']:
                self.assertNotEqual(update_mode(tr,mode),mode)
