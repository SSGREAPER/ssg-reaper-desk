"""Free local FFmpeg worker for explicit clip ranges and music-video assembly.

Inputs must be owned, licensed or otherwise authorized for the intended use.
Does not discover highlights, generate visuals, or determine documentary truth.
"""
from __future__ import annotations
import argparse
import json
import math
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from job_controller import media_receipt

def run(args):
    result = subprocess.run(args, check=True, capture_output=True, text=True)
    return result.stdout

def probe(path):
    return json.loads(run(["ffprobe","-v","error","-show_format","-show_streams","-of","json",str(path)]))

def duration(path):
    value=float(probe(path)["format"]["duration"])
    if not math.isfinite(value) or value <= 0:
        raise ValueError("invalid media duration")
    return value

def validate_range(source, start, end):
    if not all(math.isfinite(x) for x in (start,end)) or start < 0 or end <= start or end > duration(source)+0.001:
        raise ValueError("range outside source duration")

def render_clips(segments, output, vertical=False, music=None):
    if not segments:
        raise ValueError("no segments")
    output=Path(output).resolve()
    if output.exists() or output.suffix.lower()!=".mp4":
        raise ValueError("output must be a new .mp4")
    output.parent.mkdir(parents=True,exist_ok=True)
    width,height=(720,1280) if vertical else (1280,720)
    with TemporaryDirectory(dir=output.parent) as td:
        td=Path(td)
        parts=[]
        for index,s in enumerate(segments):
            source=Path(s["source"]).resolve()
            receipt=media_receipt(source)
            if "expected_sha256" in s and s["expected_sha256"] != receipt["sha256"]:
                raise ValueError("source changed since candidate selection")
            start,end=float(s["start"]),float(s["end"])
            validate_range(source,start,end)
            info=probe(source)
            if not any(x["codec_type"]=="video" for x in info["streams"]):
                raise ValueError("source has no video stream")
            if not s.get("rights") or not s.get("provenance"):
                raise ValueError("rights and provenance assertions required")
            part=td/f"{index:05d}.mp4"
            has_audio=any(x["codec_type"]=="audio" for x in info["streams"])
            cmd=["ffmpeg","-nostdin","-v","error","-y","-ss",str(start),"-i",str(source)]
            if not has_audio:
                cmd+=["-f","lavfi","-i","anullsrc=r=48000:cl=stereo"]
            cmd+=["-t",str(end-start),"-map","0:v:0","-map","0:a:0" if has_audio else "1:a:0",
                  "-vf",f"scale=w='max(2,trunc(min({width},{height}*dar)/2)*2)':h='max(2,trunc(min({height},{width}/dar)/2)*2)',setsar=1,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,fps=30",
                  "-c:v","libx264","-preset","fast","-crf","20","-pix_fmt","yuv420p",
                  "-af","apad","-c:a","aac","-ar","48000","-ac","2","-shortest",str(part)]
            run(cmd)
            if receipt != media_receipt(source):
                raise ValueError("source changed while rendering")
            parts.append({"file":part,"source":receipt,"start":start,"end":end,"rights":s["rights"],"provenance":s["provenance"]})
        listing=td/"concat.txt"
        listing.write_text("".join(f"file '{p['file'].name}'\n" for p in parts))
        combined=td/"combined.mp4"
        run(["ffmpeg","-nostdin","-v","error","-y","-f","concat","-safe","1","-i",str(listing),"-c","copy",str(combined)])
        final=td/"final.mp4"
        music_record=None
        if music:
            song=Path(music["source"]).resolve()
            music_record=media_receipt(song)
            if "expected_sha256" in music and music["expected_sha256"] != music_record["sha256"]:
                raise ValueError("music changed since selection")
            if not music.get("rights") or not music.get("provenance"):
                raise ValueError("music rights and provenance assertions required")
            if duration(song)+0.05 < duration(combined):
                raise ValueError("music shorter than visuals; explicitly trim visuals or supply longer music")
            run(["ffmpeg","-nostdin","-v","error","-y","-i",str(combined),"-i",str(song),"-map","0:v:0","-map","1:a:0","-c:v","copy","-c:a","aac","-shortest","-movflags","+faststart",str(final)])
            if music_record != media_receipt(song):
                raise ValueError("music changed while rendering")
            music_record.update({"rights":music["rights"],"provenance":music["provenance"]})
        else:
            run(["ffmpeg","-nostdin","-v","error","-y","-i",str(combined),"-c","copy","-movflags","+faststart",str(final)])
        # Decode complete output and check it has both streams before publication handoff.
        run(["ffmpeg","-nostdin","-v","error","-xerror","-i",str(final),"-f","null","-"])
        metadata=probe(final)
        if not {"video","audio"} <= {s["codec_type"] for s in metadata["streams"]}:
            raise ValueError("output missing video or audio")
        if output.exists():
            raise FileExistsError(output)
        # Exclusive-create an output to avoid silently replacing another render.
        import shutil
        with output.open("xb") as dst, final.open("rb") as src:
            shutil.copyfileobj(src,dst)
        return {"asset":media_receipt(output),"duration":duration(output),"width":width,"height":height,
                "segments":[{k:v for k,v in p.items() if k!="file"} for p in parts],"music":music_record,
                "technical_decode":"PASS","editorial_review":"required"}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("manifest");p.add_argument("output");p.add_argument("--vertical",action="store_true")
    a=p.parse_args()
    data=json.loads(Path(a.manifest).read_text(encoding="utf-8"))
    print(json.dumps(render_clips(data["segments"],a.output,a.vertical,data.get("music")),indent=2))
if __name__=="__main__": main()
