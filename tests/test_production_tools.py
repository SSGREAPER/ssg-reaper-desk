import json
import math
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import production_tools as tools
from job_controller import media_receipt
from media_worker import render_clips

class TranscriptTests(unittest.TestCase):
    def test_keyword_ranking_preserves_complete_utterances(self):
        cues=[{"start":0,"end":2,"text":"hello world"},{"start":2,"end":5,"text":"patch changes recoil"},
              {"start":5,"end":8,"text":"this is important context"}]
        result=tools.rank_transcript(cues, "patch recoil", 10, 1, 5)
        self.assertEqual((result[0]["start"],result[0]["end"]), (2,5))
        self.assertEqual(result[0]["text"], "patch changes recoil")
        self.assertTrue(result[0]["review_required"])
        self.assertEqual(tools.rank_transcript(cues,"unmatched",10,1,5),[])
        # A keyword in the final short cue must extend backwards to a valid window.
        late=[{"start":0,"end":15,"text":"unrelated opening material"},
              {"start":15,"end":16,"text":"recoil"}]
        result=tools.rank_transcript(late,"recoil",16)
        self.assertEqual(len(result),1)
        self.assertEqual((result[0]["start"],result[0]["end"]),(0,16))


    def test_local_semantic_ranking_uses_local_model_and_deduplicates(self):
        import types
        with tempfile.TemporaryDirectory() as d:
            model_dir=Path(d)/"embedding-model";model_dir.mkdir()
            calls={}
            class FakeModel:
                def __init__(self,path,**kwargs):
                    calls["path"]=path;calls["kwargs"]=kwargs
                def encode(self,texts,**kwargs):
                    calls["texts"]=texts;calls["encode_kwargs"]=kwargs
                    # Candidate order: first cue, first+second, second, third.
                    return [[1.,0.],[.9,.1],[.95,.05],[.1,.9],[.2,.8],[.15,.85]]
            fake=types.ModuleType("sentence_transformers");fake.SentenceTransformer=FakeModel
            old=sys.modules.get("sentence_transformers");sys.modules["sentence_transformers"]=fake
            try:
                cues=[{"start":0,"end":2,"text":"the vehicle failed"},{"start":2,"end":4,"text":"because the engine overheated"},
                      {"start":4,"end":6,"text":"the team repaired it"}]
                result=tools.rank_semantic(cues,"mechanical breakdown",6,model_dir,1,5,5)
            finally:
                if old is None:sys.modules.pop("sentence_transformers",None)
                else:sys.modules["sentence_transformers"]=old
            self.assertEqual(calls["kwargs"],{"device":"cpu","local_files_only":True})
            self.assertTrue(calls["encode_kwargs"]["normalize_embeddings"])
            self.assertEqual(result[0]["ranking_method"],"local_sentence_embedding")
            self.assertTrue(result[0]["review_required"])
            # The two highest scoring windows substantially overlap, so only one survives.
            self.assertEqual(len([x for x in result if x["start"]==0]),1)
            self.assertEqual(result[0]["start"],0)
            with self.assertRaisesRegex(ValueError,"existing local"):
                tools.rank_semantic(cues,"mechanical breakdown",6,Path(d)/"missing",1,5)

    def test_semantic_selection_builds_hash_bound_render_manifest(self):
        from unittest.mock import patch
        receipt={"path":"/private/source.mp4","sha256":"a"*64}
        transcript={"source":receipt}
        candidates={"source":receipt,"ranking_method":"local_sentence_embedding","query":"engine failure",
                    "candidates":[{"id":"candidate-001","start":12.0,"end":32.0,"semantic_score":.91,"review_required":True},
                                  {"id":"candidate-002","start":40.0,"end":60.0,"semantic_score":.82,"review_required":True}]}
        with patch.object(tools,"media_receipt",return_value=receipt), patch.object(tools,"validate_range") as validate:
            manifest=tools.build_semantic_manifest(transcript,candidates,["candidate-002"],"licensed source","creator-provided clip")
        self.assertEqual(len(manifest["segments"]),1)
        segment=manifest["segments"][0]
        self.assertEqual(segment["candidate_id"],"candidate-002")
        self.assertEqual(segment["expected_sha256"],receipt["sha256"])
        self.assertEqual(segment["start"],40.0)
        self.assertEqual(manifest["editorial_review"],"required")
        validate.assert_called_once_with(receipt["path"],40.0,60.0)
        with patch.object(tools,"media_receipt",return_value=receipt):
            with self.assertRaisesRegex(ValueError,"same source receipt"):
                tools.build_semantic_manifest(transcript,{**candidates,"source":{**receipt,"sha256":"b"*64}},["candidate-001"],"rights","origin")
            with self.assertRaisesRegex(ValueError,"unknown semantic candidate"):
                tools.build_semantic_manifest(transcript,candidates,["candidate-999"],"rights","origin")

    def test_reject_overlapping_or_invalid_cues(self):
        for cues in [[{"start":0,"end":2,"text":"a"},{"start":1,"end":4,"text":"b"}],
                     [{"start":0,"end":11,"text":"out of bounds"}],
                     [{"start":0,"end":1,"text":"  "}]]:
            with self.subTest(cues=cues), self.assertRaises(ValueError):
                tools.validate_cues(cues,10)

    def test_srt_rebases_and_escapes_multiline_text(self):
        text=tools.srt_text([{"start":.25,"end":1.5,"text":"It's 50%: [test]"}])
        self.assertEqual(text,"1\n00:00:00,250 --> 00:00:01,500\nIt's 50%: [test]\n\n")

@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg required")
class RealMediaTests(unittest.TestCase):
    def test_captions_require_matching_source_and_render(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d); source=p/"source.mp4"
            subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","color=c=black:s=320x180:r=24:d=2","-c:v","libx264",str(source)],check=True)
            receipt=media_receipt(source)
            report={"source":receipt,"cues":[{"start":.2,"end":1.5,"text":"SSG REAPER test: 50%"}]}
            result=tools.caption_preview(source,report,p/"captioned.mp4")
            self.assertEqual(result["technical_decode"],"PASS")
            self.assertEqual(result["caption_count"],1)
            # On a black test source, burned-in white glyphs must change decoded pixels.
            frame=subprocess.check_output(["ffmpeg","-v","error","-ss","0.8","-i",str(p/"captioned.mp4"),"-frames:v","1","-pix_fmt","gray","-f","rawvideo","-"])
            self.assertGreater(max(frame),150)
            report["source"]["sha256"]="0"*64
            with self.assertRaises(ValueError):tools.caption_preview(source,report,p/"bad.mp4")

    def test_onsets_from_real_click_track_and_synced_render(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d); song=p/"clicks.wav"; rate=8000
            with wave.open(str(song),"wb") as f:
                f.setparams((1,2,rate,0,"NONE","not compressed"))
                # Pulses on .5, 1, 1.5, 2, 2.5 seconds, plus initial silence.
                f.writeframes(b"".join(struct.pack("<h",int(26000*math.sin(2*math.pi*440*i/rate)) if i>=rate//2 and i%(rate//2)<rate//25 else 0) for i in range(3*rate)))
            report=tools.music_onsets(song,"synthetic test tone","generated fixture")
            for beat in [.5,1,1.5,2,2.5]:
                self.assertTrue(any(abs(t-beat)<=.06 for t in report["onsets"]),report["onsets"])
            grid=report["beat_grid"]
            self.assertEqual(grid["status"],"estimated")
            self.assertAlmostEqual(grid["bpm"],120,delta=3)
            self.assertEqual(grid["downbeats"],"not inferred")
            self.assertTrue(any(abs(t-1.5)<=.06 for t in grid["beats"]),grid)
            source=p/"visual.mp4"
            subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","color=c=blue:s=160x90:r=30:d=2","-c:v","libx264",str(source)],check=True)
            visuals=[{"source":str(source),"start":0,"end":2,"rights":"fixture","provenance":"test"}]*2

            # A selected visual must not silently adopt a replacement file hash.
            stale_visual=dict(visuals[0],expected_sha256="0"*64)
            with self.assertRaisesRegex(ValueError,"visual changed"):
                tools.music_manifest(report,[stale_visual,visuals[1]],[1.0,2.0])
            manifest=tools.music_manifest(report,visuals,[1.0,2.0])
            self.assertEqual([x["end"]-x["start"] for x in manifest["segments"]],[1,1])
            result=render_clips(manifest["segments"],p/"music.mp4",music=manifest["music"])
            self.assertAlmostEqual(result["duration"],2,delta=.2)
            self.assertEqual(result["technical_decode"],"PASS")
            with self.assertRaises(ValueError):tools.music_manifest(report,visuals,[1.0,2.9])
            stale=dict(manifest["music"],expected_sha256="0"*64)
            with self.assertRaisesRegex(ValueError,"music changed"):
                render_clips(manifest["segments"],p/"stale.mp4",music=stale)


    def test_offline_transcription_uses_local_model_and_returns_timed_cues(self):
        import types
        with tempfile.TemporaryDirectory() as d:
            p=Path(d); source=p/"voice.wav"; rate=8000
            with wave.open(str(source),"wb") as f:
                f.setparams((1,2,rate,0,"NONE","not compressed"))
                f.writeframes(b"".join(struct.pack("<h",int(5000*math.sin(2*math.pi*220*i/rate))) for i in range(rate*2)))
            model_dir=p/"local-model";model_dir.mkdir()
            calls={}
            class Info:
                language="en"
                language_probability=.99
            class FakeModel:
                def __init__(self,path,**kwargs):
                    calls["path"]=path;calls["kwargs"]=kwargs
                def transcribe(self,path,**kwargs):
                    calls["transcribe"]=kwargs
                    return iter([types.SimpleNamespace(start=.1,end=1.2,text="  locally transcribed words  ")]),Info()
            fake=types.ModuleType("faster_whisper");fake.WhisperModel=FakeModel
            old=sys.modules.get("faster_whisper");sys.modules["faster_whisper"]=fake
            try:
                result=tools.transcribe_local(source,model_dir,"en")
            finally:
                if old is None:sys.modules.pop("faster_whisper",None)
                else:sys.modules["faster_whisper"]=old
            self.assertEqual(result["cues"],[{"start":.1,"end":1.2,"text":"locally transcribed words"}])
            self.assertEqual(result["transcription_status"],"machine-generated; human verification required")
            self.assertTrue(calls["kwargs"]["local_files_only"])
            self.assertEqual(calls["kwargs"]["device"],"cpu")
            self.assertEqual(calls["transcribe"]["language"],"en")
            with self.assertRaisesRegex(ValueError,"existing local"):
                tools.transcribe_local(source,p/"missing-model")

    def test_motion_card_real_render(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"motion.mp4"
            result=tools.motion_card("TEST TITLE",p,seconds=2,vertical=True)
            self.assertEqual(result["asset_type"],"generated editorial graphic")
            self.assertEqual(result["technical_decode"],"PASS")
            self.assertEqual((result["width"],result["height"]),(720,1280))
            self.assertAlmostEqual(result["duration"],2,delta=.1)
            before=subprocess.check_output(["ffmpeg","-v","error","-ss","0.05","-i",str(p),"-frames:v","1","-f","rawvideo","-pix_fmt","gray","-"])
            after=subprocess.check_output(["ffmpeg","-v","error","-ss","1","-i",str(p),"-frames:v","1","-f","rawvideo","-pix_fmt","gray","-"])
            self.assertNotEqual(before,after)
