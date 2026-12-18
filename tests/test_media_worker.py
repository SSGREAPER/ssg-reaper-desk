import shutil,sys,tempfile,unittest,subprocess
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from media_worker import render_clips

@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg not installed")
class MediaTests(unittest.TestCase):
    def test_real_render(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)
            fixture=p/"synthetic_test_only.mp4"
            subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","color=c=blue:s=320x180:r=30","-f","lavfi","-i","sine=frequency=440","-t","2","-c:v","libx264","-c:a","aac",str(fixture)],check=True)
            s={"source":str(fixture),"start":0.1,"end":0.7,"rights":"generated test fixture","provenance":"synthetic test only"}
            result=render_clips([s,s],p/"clip.mp4",True)
            self.assertEqual(result["technical_decode"],"PASS")
            self.assertEqual(result["width"],720)
            self.assertAlmostEqual(result["duration"],1.2,delta=.2)
            self.assertGreater((p/"clip.mp4").stat().st_size,0)
            with self.assertRaises(ValueError):render_clips([s],p/"clip.mp4")
            song=p/"original_test_tone.wav"
            subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","sine=frequency=880","-t","3",str(song)],check=True)
            result=render_clips([s],p/"music.mp4",music={"source":str(song),"rights":"test fixture","provenance":"synthetic test tone"})
            self.assertEqual(result["technical_decode"],"PASS")
            self.assertIsNotNone(result["music"])

    def test_anamorphic_source_preserves_display_ratio(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)
            fixture=p/"anamorphic_test_only.mp4"
            subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","color=c=white:s=720x576:r=30","-vf","setsar=16/15","-t","1","-c:v","libx264",str(fixture)],check=True)
            segment={"source":str(fixture),"start":0.0,"end":0.5,"rights":"generated test fixture","provenance":"synthetic test only"}
            result=render_clips([segment],p/"wide.mp4")
            self.assertEqual(result["technical_decode"],"PASS")
            # A 4:3 image in a 1280x720 square-pixel frame must occupy 960x720.
            # Read a center scanline from the decoded output, not the metadata.
            line=subprocess.check_output(["ffmpeg","-v","error","-i",str(p/"wide.mp4"),"-vf","format=gray,crop=1280:1:0:360","-frames:v","1","-f","rawvideo","-"])
            lit=[x for x,value in enumerate(line) if value>128]
            self.assertTrue(lit)
            self.assertAlmostEqual(lit[0],160,delta=2)
            self.assertAlmostEqual(lit[-1],1119,delta=2)
