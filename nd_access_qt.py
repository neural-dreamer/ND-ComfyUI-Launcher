# SPDX-License-Identifier: GPL-3.0-or-later
"""Local owner controls. Profiles are templates, never remote rights."""
from copy import deepcopy
import json
from PySide6.QtWidgets import (QDialog, QComboBox, QDialogButtonBox, QHBoxLayout, QVBoxLayout,
    QFormLayout, QLabel, QLineEdit, QInputDialog, QListWidget, QListWidgetItem, QMessageBox, QTreeWidgetItem)
from PySide6.QtCore import Qt, QSignalBlocker
from nd_graphs import Refused
import nd_access as access

TITLES=("Только промпт","Генерация изображений","Творческий","Полный доступ к параметрам")
GROUPS=("Текст","Размеры","Сэмплер","Модели и LoRA","Варианты","Прочее")


def finish(dialog,box,callback=None):
    buttons=QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    box.addWidget(buttons)
    buttons.accepted.connect(callback or dialog.accept)
    buttons.rejected.connect(dialog.reject)
    return buttons


def select_clients(control,path):
    from nd_api_qt import AccessDialog
    from nd_generation_qt import Tasks,LEVELS
    from nd_user_graph_qt import Review,relative,problem
    if not path:
        return
    t=control.tr
    control.publish()
    hub=control.store()
    snap=hub.snapshot
    clients=[c for c in hub.clients() if not c["revoked"] and c["build"]==snap.target.build_id]
    if not clients:
        control.manage_clients()
        return
    name=relative(path,snap.root/"ComfyUI/user/default/workflows")
    if not name:
        QMessageBox.warning(control.window,t("Воркфлоу"),t("Выберите JSON из каталога воркфлоу"))
        return
    d=QDialog(control.window)
    d.setWindowTitle(t("Разрешить для API"))
    box=QVBoxLayout(d)
    box.addWidget(QLabel(t("Клиенты")))
    listing=QListWidget()
    box.addWidget(listing)
    for c in clients:
        item=QListWidgetItem(c["name"]+" · "+c["id"][:10],listing)
        item.setCheckState(Qt.Checked if len(clients)==1 else Qt.Unchecked)
    buttons=finish(d,box)
    def chosen():
        return [c for i,c in enumerate(clients) if listing.item(i).checkState()==Qt.Checked]
    def update():
        buttons.button(QDialogButtonBox.Ok).setEnabled(bool(chosen()))
    listing.itemChanged.connect(update)
    update()
    if len(clients)>1 and not d.exec():
        return
    if hub.snapshot.target!=snap.target:
        return
    owner=AccessDialog(control)
    selected=chosen()
    library=Tasks(owner,selected[0])
    try:
        r=Review(library,LEVELS,name)
        r.clients=[c["id"] for c in selected]
        r.setWindowTitle(t("Разрешить для API")+" · "+", ".join(c["name"] for c in selected))
        if r.exec():
            library.refresh()
            library.exec()
    except (ValueError,Refused,OSError,TypeError) as exc:
        problem(library,exc)
    finally:
        owner.deleteLater()
        d.deleteLater()


def setup(review,layout,form):
    from nd_user_graph_qt import OptionalLimit
    from nd_generation_contract import MAX_ITERATION
    r=review
    t=r.t
    r.clients=[r.tasks.client]
    r.fields=access.describe(r.doc,r.graph)
    r.bounds={}
    r.choices={}
    r.catalog=None
    r.daily=OptionalLimit(t,1,MAX_ITERATION)
    r.daily.unlimited.setChecked(True)
    r.daily.changed.connect(r.update_submit)
    form.addRow(t("В сутки · UTC"),r.daily)
    row=QHBoxLayout()
    expiry=QComboBox()
    for text,n in zip(("Быстрый выбор","Один запуск","24 часа","7 дней","30 дней","До отзыва"),(0,-1,24,168,720,None)):
        expiry.addItem(t(text),n)
    def apply_term(i):
        n=expiry.itemData(i)
        if n==-1:
            r.budget.unlimited.setChecked(False)
            r.budget.number.setText("1")
        elif n!=0:
            r.hours.unlimited.setChecked(n is None)
            if n:
                r.hours.number.setText(str(n))
        expiry.setCurrentIndex(0)
    expiry.activated.connect(apply_term)
    row.addWidget(expiry)
    r.search=QLineEdit()
    r.search.setPlaceholderText(t("Поиск по параметрам и нодам"))
    row.addWidget(r.search,1)
    r.groups=QComboBox()
    r.groups.addItem(t("Все группы"),None)
    for title,group in zip(GROUPS,access.GROUPS):
        r.groups.addItem(t(title),group)
    row.addWidget(r.groups)
    layout.addLayout(row)
    r.search.textChanged.connect(lambda:filter_rows(r))
    r.groups.currentIndexChanged.connect(lambda:filter_rows(r))
    row=QHBoxLayout()
    r.profiles=QComboBox()
    r.profiles.setAccessibleName(t("Пресет доступа к параметрам"))
    r.profiles.setToolTip(t("Пресет отмечает параметры, которые клиент сможет менять. Свой выбор можно сохранить для других заданий."))
    row.addWidget(r.profiles,1)
    button=r.tasks.owner.control.button
    row.addWidget(button(t("Разрешить всё"),lambda:mark(r,True)))
    row.addWidget(button(t("Снять всё"),lambda:mark(r,False)))
    row.addWidget(button(t("Сохранить пресет"),lambda:save(r)))
    r.delete_preset=button(t("Удалить пресет"),lambda:remove(r))
    row.addWidget(r.delete_preset)
    r.profiles.currentIndexChanged.connect(
        lambda _:r.delete_preset.setEnabled(isinstance(r.profiles.currentData(),dict)))
    load_profiles(r)
    r.profiles.activated.connect(lambda i:apply_profile(r,i))
    layout.addLayout(row)


def items(r):
    for i in range(r.tree.topLevelItemCount()):
        item=r.tree.topLevelItem(i)
        yield item,item.data(0,Qt.UserRole)


def policy(r):
    keys=[key for item,key in items(r) if item.checkState(0)==Qt.Checked]
    return dict(keys=keys,bounds={k:v for k,v in r.bounds.items() if k in keys},
                choices={k:v for k,v in r.choices.items() if k in keys},ids={k:r.fields[k]["id"] for k in keys})


def filter_rows(r):
    phrase=r.search.text().strip().casefold()
    group=r.groups.currentData()
    for item,key in items(r):
        c=r.fields[key]
        item.setHidden(bool(group and c["group"]!=group or phrase not in (key+" "+c["id"]+" "+c["title"]).casefold()))


def mark(r,on):
    for item,key in items(r):
        if not item.isHidden():
            item.setCheckState(0,Qt.Checked if on else Qt.Unchecked)


def load_profiles(r):
    r.profiles.clear()
    r.profiles.setPlaceholderText(r.t("Выберите пресет доступа…"))
    for title,name in zip(TITLES,access.PRESETS):
        r.profiles.addItem(r.t(title),name)
    for title,data in r.tasks.store.profiles().items():
        r.profiles.addItem(title,data)
    r.profiles.setCurrentIndex(-1)
    r.delete_preset.setEnabled(False)


def custom_selection(r):
    r.profiles.setPlaceholderText(r.t("Свой выбор"))
    r.profiles.setCurrentIndex(-1)


def restore(r,p):
    keys={k for k in p["keys"] if k in r.fields and p.get("ids",{}).get(k)==r.fields[k]["id"]}
    r.choices=deepcopy({k:v for k,v in p.get("choices",{}).items() if k in keys})
    r.bounds=deepcopy({k:v for k,v in p.get("bounds",{}).items() if k in keys})
    with QSignalBlocker(r.tree):
        for item,k in items(r):
            item.setCheckState(0,Qt.Checked if k in keys else Qt.Unchecked)
            display(r,item,k)


def apply_profile(r,i):
    p=r.profiles.itemData(i)
    if isinstance(p,str):
        keys=access.preset(r.fields,p)
        p=dict(keys=keys,ids={k:r.fields[k]["id"] for k in keys})
    if p:
        restore(r,p)


def save(r):
    title,ok=QInputDialog.getText(r,r.t("Сохранить пресет"),r.t("Название"),
                                text=r.profiles.currentText() if isinstance(r.profiles.currentData(),dict) else "")
    if ok and 0<len(title.strip())<=60 and title.isprintable():
        r.tasks.store.profile(title.strip(),policy(r))
        load_profiles(r)
        # A user-defined name can match a translated built-in title.
        r.profiles.setCurrentIndex(next(i for i in range(len(TITLES),r.profiles.count())
                                        if r.profiles.itemText(i)==title.strip()))


def remove(r):
    if isinstance(r.profiles.currentData(),dict) and QMessageBox.question(
            r,r.t("Удалить пресет"),r.t("Удалить пресет «{0}»?",r.profiles.currentText()))==QMessageBox.Yes:
        r.tasks.store.profile(r.profiles.currentText())
        load_profiles(r)
        custom_selection(r)


def display(r,item,k):
    c=r.fields[k]
    v=c.get("default","")
    if c["group"]=="prompt":
        v=r.graph[c["node"]]["inputs"][c["input"]]
    if k=="loras":
        v=" · ".join(x["name"] for x in v if x["on"]) or "—"
    value=str(v).replace("\n"," ")
    if k in r.bounds:
        value+="   ["+" … ".join(map(str,r.bounds[k]))+"]"
    if k in r.choices:
        value+="   ("+str(len(r.choices[k]))+")"
    item.setText(2,value)
    desc=c["title"]+" · "+c["id"]+" · "+c["type"]+" "+c["unit"]
    if "minimum" in c:
        desc+="\n"+str(c["minimum"])+" … "+str(c["maximum"])
    if c.get("consumers"):
        desc+="\n→ "+", ".join(c["consumers"])
    if c.get("depends_on"):
        desc+="\n↔ "+", ".join(c["depends_on"])
    desc+="\n"+", ".join(c.get("enum",[]))
    from html import escape
    for col in range(3):
        item.setToolTip(col,"<qt>"+escape(desc+"\n"+value).replace("\n","<br>")+"</qt>")


def configure(r):
    item=r.tree.currentItem()
    if not item:
        return
    k=item.data(0,Qt.UserRole)
    c=r.fields[k]
    t=r.t
    d=QDialog(r)
    d.setWindowTitle(k+" · "+c["id"])
    box=QVBoxLayout(d)
    if c.get("folder"):
        if r.catalog is None:
            r.catalog=access.models(r.root,{f["folder"] for f in r.fields.values() if "folder" in f})
        table=r.catalog[c["folder"]]
        selected=r.choices.get(k,[x["name"] for x in c["default"] if x["on"]] if k=="loras" else [c["default"]])
        d.resize(680,450)
        search=QLineEdit()
        search.setPlaceholderText(t("Поиск"))
        box.addWidget(search)
        listing=QListWidget()
        box.addWidget(listing)
        for name in table:
            cell=QListWidgetItem(name,listing)
            cell.setCheckState(Qt.Checked if name in selected else Qt.Unchecked)
        def cells():
            return (listing.item(i) for i in range(listing.count()))
        def filter_items():
            for cell in cells():
                cell.setHidden(search.text().casefold() not in cell.text().casefold())
        search.textChanged.connect(filter_items)
        row=QHBoxLayout()
        for title,state in (("Разрешить всё",Qt.Checked),("Снять всё",Qt.Unchecked)):
            row.addWidget(r.tasks.owner.control.button(t(title),lambda _=False,s=state:
                          [x.setCheckState(s) for x in cells() if not x.isHidden()]))
        box.addLayout(row)
        box.addWidget(QLabel(t("Список фиксируется при регистрации. Новые файлы требуют выбора.")))
        finish(d,box)
        if d.exec():
            chosen={x.text():table[x.text()] for x in cells() if x.checkState()==Qt.Checked}
            if chosen!=r.choices.get(k):
                r.choices[k]=chosen
                custom_selection(r)
            display(r,item,k)
    elif "minimum" in c:
        form=QFormLayout()
        box.addLayout(form)
        a,b=r.bounds.get(k,("",""))
        low,high=QLineEdit(str(a)),QLineEdit(str(b))
        low.setPlaceholderText(str(c["minimum"]))
        high.setPlaceholderText(str(c["maximum"]))
        form.addRow(t("Минимум"),low)
        form.addRow(t("Максимум"),high)
        box.addWidget(QLabel(t("Оставьте обе границы пустыми, чтобы снять ограничения.")))
        finish(d,box)
        if d.exec():
            parse=int if c["type"]=="integer" else float
            try:
                if not low.text() and not high.text():
                    r.bounds.pop(k,None)
                else:
                    lo=parse(low.text().replace(",",".")) if low.text() else c["minimum"]
                    hi=parse(high.text().replace(",",".")) if high.text() else c["maximum"]
                    if not c["minimum"]<=lo<=hi<=c["maximum"]:
                        raise ValueError
                    r.bounds[k]=[lo,hi]
                display(r,item,k)
            except ValueError:
                QMessageBox.warning(r,k,t("Проверьте диапазон."))
    else:
        QMessageBox.information(r,k,item.toolTip(0))


def preview(r):
    fields=policy(r)
    test=QDialog(r)
    test.setWindowTitle(r.t("Предпросмотр"))
    outer=QVBoxLayout(test)
    from PySide6.QtWidgets import QPlainTextEdit
    editor=QPlainTextEdit()
    editor.setPlainText("{}")
    outer.addWidget(QLabel(r.t("Параметры JSON для проверки без запуска")))
    outer.addWidget(editor)
    result=QPlainTextEdit()
    result.setReadOnly(True)
    outer.addWidget(result)
    def inspect():
        try:
            params=json.loads(editor.toPlainText())
            if not isinstance(params,dict) or not all(access.gc.value_ok(k,v) for k,v in params.items()):
                raise Refused("invalid_parameters")
            sealed=access.seal(r.root,r.doc,r.graph,fields)
            doc=access.project(r.doc,r.graph,sealed)
            _,_,data=access.prepare(r.root,doc,r.graph,sealed,params)
            result.setPlainText(json.dumps(data,ensure_ascii=False,indent=2))
        except (ValueError,TypeError,Refused,OSError) as ex:
            result.setPlainText(str(ex))
    outer.addWidget(r.tasks.owner.control.button(r.t("Проверить"),inspect))
    inspect()
    test.resize(610,450)
    test.exec()


def manage(tasks,levels):
    from nd_user_graph_qt import OptionalLimit,Review
    t=tasks.t
    store=tasks.store
    row=tasks.owner.selected(tasks.tree)
    if not row:
        return
    ticket=row["ticket"]
    with store.hub.lock:
        grant=store.grant(tasks.client,ticket)
    dialog=QDialog(tasks)
    dialog.setWindowTitle(t("Срок и доступ…"))
    box=QVBoxLayout(dialog)
    form=QFormLayout()
    daily=OptionalLimit(t,row.get("daily") or 1,access.gc.MAX_ITERATION)
    daily.unlimited.setChecked(not row.get("daily"))
    term=OptionalLimit(t,24,access.gc.MAX_HOURS)
    from PySide6.QtWidgets import QCheckBox
    change=QCheckBox(t("Новый срок с текущего момента"))
    term.setEnabled(False)
    change.toggled.connect(term.setEnabled)
    form.addRow(t("В сутки · UTC"),daily)
    form.addRow(change)
    form.addRow(t("Срок действия, ч"),term)
    box.addLayout(form)
    if "policy" in grant:
        def review():
            from nd_user_graph_qt import problem
            try:
                r=Review(tasks,levels,grant["workflow"])
                restore(r,grant["policy"])
                custom_selection(r)
                changes=access.diff(grant["baseline"],r.doc,r.graph)
                if grant["policy"]["choices"]:
                    current=access.models(r.root,{f["folder"] for f in r.fields.values() if "folder" in f})
                    for k,chosen in grant["policy"]["choices"].items():
                        if k in r.fields:
                            available=current.get(r.fields[k].get("folder"),{})
                            if any(available.get(n)!=meta for n,meta in chosen.items()):
                                changes["changed"].append(k)
                                r.choices.pop(k,None)
                keys=changes["added"]+changes["changed"]+changes["removed"]
                if changes["models"] or changes["graph"] or keys:
                    QMessageBox.information(dialog,t("Изменения"),
                        t("Граф или модели изменились. Проверьте параметры нового задания.")+"\n"+", ".join(keys))
                    for item,k in items(r):
                        if k in keys:
                            item.setCheckState(0,Qt.Unchecked)
                else:
                    r.edit_ticket=ticket
                    r.submit.setText(t("Сохранить"))
                    r.hours.setDisabled(True)
                    r.daily.setDisabled(True)
                    r.budget.setDisabled(True)
                    r.mode.setCurrentIndex(r.mode.findData(grant["mode"]))
                    r.mode.setDisabled(True)
                    r.links.setChecked(grant.get("links",False))
                    r.local_links.setChecked(grant.get("local_links",False))
                    r.links.setDisabled(True)
                    r.local_links.setDisabled(True)
                    r.remote_inputs.setChecked(grant.get("client_files",False))
                    r.remote_inputs.setDisabled(True)
                    if r.refs:
                        r.pick.setDisabled(True)
                    r.submit.setEnabled(True)
                if r.exec():
                    dialog.reject()
            except (ValueError,Refused,OSError) as exc:
                problem(tasks,exc)
        box.addWidget(tasks.owner.control.button(t("Пересмотреть параметры…"),review))
    def apply():
        if daily.valid() and (not change.isChecked() or term.valid()):
            store.manage(tasks.client,ticket,daily=daily.value(),hours=term.value() if change.isChecked() else 0)
            dialog.accept()
    finish(dialog,box,apply)
    dialog.exec()


def show_locked(r):
    d=QDialog(r)
    d.setWindowTitle(r.t("Недоступные параметры…"))
    d.resize(730,460)
    box=QVBoxLayout(d)
    search=QLineEdit()
    search.setPlaceholderText(r.t("Поиск по параметрам и нодам"))
    box.addWidget(search)
    labels={"fixed":r.t("Фиксировано графом"),"opaque":r.t("Нет адаптера виджета"),
            "inactive":r.t("Неактивная ветка")}
    tree=r.tasks.owner.tree(box,"fixedInputs",[240,220,220],[r.t("Нода и вход"),r.t("Тип"),r.t("Источник")])
    for ident,title,reason in access.locked_fields(r.graph,r.fields):
        QTreeWidgetItem(tree,[ident,title,labels.get(reason,reason)])
    def filter_locked(s):
        for i in range(tree.topLevelItemCount()):
            item=tree.topLevelItem(i)
            item.setHidden(s.casefold() not in " ".join(item.text(k) for k in range(3)).casefold())
    search.textChanged.connect(filter_locked)
    close=QDialogButtonBox(QDialogButtonBox.Close)
    close.rejected.connect(d.reject)
    box.addWidget(close)
    d.exec()
