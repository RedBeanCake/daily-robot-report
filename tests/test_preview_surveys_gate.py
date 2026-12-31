"""Unit-test exact release lock and passive HTML transformation."""
import hashlib,json
from pathlib import Path
from tempfile import TemporaryDirectory
import sys,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from build_preview import panels
from survey_release import checked,make_manifest,transform,digest,FIXTURE

def sample(slug,extra=''):
    return ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>Test '
            +slug+'</title><style>body{font-size:18px;scroll-behavior:smooth}</style></head>'
            '<body id="top"><h1>Test-only document '+slug+'</h1><p id="p">Test fixture. '+('A '*220)
            +'</p><a href="#p">Anchor</a><a href="https://arxiv.org/abs/2501.00001v1">Source</a>'
            +extra+'</body></html>').encode()

class SurveyGate(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.root=Path(self.tmp.name)
        self.folder=self.root/'preview/survey-source';self.folder.mkdir(parents=True)
        (self.root/'scripts').mkdir();self.lock=self.root/'scripts/preview-surveys-review.json';self.pins={}
        for slug in panels:
            b=sample(slug);(self.folder/(slug+'.html')).write_bytes(b);self.pins[slug]=digest(b)
        self.manifest=make_manifest(self.folder,panels,self.pins);self.write()
    def tearDown(self):self.tmp.cleanup()
    def write(self):self.lock.write_text(json.dumps(self.manifest))
    def test_exact(self):
        blobs,_=checked(self.root,panels);self.assertEqual(set(blobs),panels)
        for slug,b in blobs.items():
            self.assertEqual(digest(b),self.manifest['surveys'][slug]['published_sha256'])
            self.assertIn(f'../#map/{slug}/survey'.encode(),b)
            self.assertIn(b"script-src 'none'",b)
    def test_missing(self):
        (self.folder/'wam.html').unlink()
        with self.assertRaises(ValueError):checked(self.root,panels)
    def test_extra(self):
        (self.folder/'draft.html').write_text('draft')
        with self.assertRaises(ValueError):checked(self.root,panels)
    def test_hash_mismatch(self):
        p=self.folder/'wam.html';p.write_bytes(p.read_bytes()+b' ')
        with self.assertRaises(ValueError):checked(self.root,panels)
    def test_transformed_hash_mismatch(self):
        self.manifest['surveys']['wam']['published_sha256']='0'*64;self.write()
        with self.assertRaises(ValueError):checked(self.root,panels)
    def test_manifest_incomplete(self):
        del self.manifest['surveys']['wam'];self.write()
        with self.assertRaises(ValueError):checked(self.root,panels)
    def test_manifest_test_only(self):
        self.manifest['review']='local-test-only';self.write()
        with self.assertRaises(ValueError):checked(self.root,panels)
        self.assertEqual(len(checked(self.root,panels,test_only=True)[0]),20)
    def test_explicit_fixture_marker(self):
        with self.assertRaises(ValueError):transform(sample('wam',FIXTURE),'wam')
    def test_symlink(self):
        p=self.folder/'wam.html';p.unlink();p.symlink_to(self.folder/'vla.html')
        with self.assertRaises(ValueError):checked(self.root,panels)
    def test_unsafe_markup(self):
        for extra in ['<script>alert(1)</script>','<img src="https://example.org/a">','<div onclick="alert(1)">a</div>',
                      '<iframe src="https://example.org"></iframe>','<a href="javascript:alert(1)">Bad</a>',
                      '<a href="//example.org">Bad</a>','<a href="https://u@example.org/">Bad</a>',
                      '<a href="https://127.0.0.1/">Bad</a>','<style>@import "https://example.com/a.css"</style>',
                      '<div style="background:url(https://example.com/a)">Bad</div>',
                      '<a href="#missing">Bad</a>','<p id="p">Duplicate</p>',
                      '<meta http-equiv="refresh" content="0; url=https://example.com">','<p>/workspace/private</p>']:
            with self.subTest(extra=extra):
                with self.assertRaises(ValueError):transform(sample('wam',extra),'wam')
if __name__=='__main__':unittest.main()
