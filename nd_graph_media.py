# SPDX-License-Identifier: GPL-3.0-or-later
"""Decode short, locally saved L12 fixtures end to end before accepting results."""
import io
import av
from nd_graphs import require


def playback(path, *, audio_rate, seconds, video_size=None, frames=0):
    data = path if isinstance(path,bytes) else path.read_bytes()
    require(len(data)<=16*1024*1024, "oversized")
    counts={"frames":0,"samples":0,"has_signal":False}
    with av.open(io.BytesIO(data), mode="r", format="mp4" if video_size else "flac", options={"protocol_whitelist":"pipe"}) as player:
        tracks=[stream.type for stream in player.streams]
        require(sorted(tracks)==(["audio","video"] if video_size else ["audio"]), "wrong_tracks")
        for frame in player.decode():
            if isinstance(frame,av.VideoFrame):
                require((frame.width,frame.height)==video_size,"wrong_size")
                counts["frames"]+=1
                require(counts["frames"]<=frames,"long_video")
            elif isinstance(frame,av.AudioFrame):
                require(frame.sample_rate==audio_rate, "wrong_rate")
                counts["samples"]+=frame.samples
                counts["has_signal"] |= any(any(bytes(p)[:frame.samples*frame.format.bytes]) for p in frame.planes)
                require(counts["samples"]<=audio_rate*seconds+2048,"long_audio")
    require(counts["has_signal"] and counts["frames"]==frames and
            abs(counts["samples"]-audio_rate*seconds)<=2048, "incomplete_media")
    return dict(tracks=tracks,**counts)

def inspect_media(data,ext):
    """Decode complete registered outputs in memory, without reopening URLs."""
    from nd_generation_contract import MAX_FILE
    require(0<len(data)<=MAX_FILE and ext in ("mp4","flac"),"oversized")
    video = ext=="mp4"
    frames=samples=width=height=rate=0
    try:
        with av.open(io.BytesIO(data),mode="r",format=ext,options={"protocol_whitelist":"pipe"}) as player:
            tracks=sorted(stream.type for stream in player.streams)
            require(tracks in (["video"],["audio","video"]) if video else tracks==["audio"],"wrong_tracks")
            duration=None
            if video:
                stream=player.streams.video[0]
                if stream.duration and stream.time_base:
                    duration=float(stream.duration*stream.time_base)
                codec=player.streams.video[0].codec_context
                require(codec.name=="h264" and 0<codec.width<=4096 and 0<codec.height<=4096,"wrong_size")
            for frame in player.decode():
                if isinstance(frame,av.VideoFrame):
                    width,height=frame.width,frame.height
                    frames+=1
                    require(frames<=120 and frames*width*height<=33554432,"long_video")
                elif isinstance(frame,av.AudioFrame):
                    rate=frame.sample_rate
                    samples+=frame.samples
                    require(8000<=rate<=96000 and samples<=rate*121,"long_audio")
        require((not video or frames>0) and ("audio" not in tracks or samples>0),"incomplete_media")
        return dict(video_seconds=duration,tracks=tracks,width=width,height=height,frames=frames,samples=samples,sample_rate=rate)
    except (av.FFmpegError,ValueError,OSError):
        from nd_graphs import Refused
        raise Refused("invalid_media") from None

def timing(items,reference_seconds=None):
    """Compare the actual timeline with the original and standalone audio."""
    videos=[f["video_seconds"] for f in items if f.get("video_seconds")]
    if not videos:
        return {}
    audio=[f["samples"]/f["sample_rate"] for f in items
           if f.get("mime")=="audio/flac" and f.get("sample_rate")]
    audio.extend(f["audio_seconds"] for f in items if f.get("video_seconds") and f.get("audio_seconds"))
    if reference_seconds:
        audio.append(reference_seconds)
    if not audio:
        return {}
    # Allow codec delay and a single frame at common frame rates.
    mismatch=any(abs(v-a)>0.1 for v in videos for a in audio)
    return dict(durations=dict(video=videos,audio=sorted(set(audio))),
                warnings=["media_duration_mismatch"] if mismatch else [])
