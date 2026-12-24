"""Replay the pinned 26-paper review with local, versioned PDFs. Writes no files."""
from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path

from scripts.plate_layout import captions, crop, raster, select, verify

# Pre-automation hand crops, in PDF points, used only for comparison here.
HAND = {
    "2612.29375v1": {"fig1":[55,172,541,475], "fig6":[55,77,541,375], "tab4":[55,77,541,303]},
    "2612.24836v1": {"fig2":[56,48,556,362], "tab1":[56,49,556,381],
                     "fig3":[58,206,306,430], "fig4":[307,206,555,430]},
}
SKIP = {("2612.13532v1","tab2"),("2612.31969v1","tab3"),
        ("2612.36281v1","tab3"),("2612.37657v1","fig4")}


def iou(a,b):
    def area(box):
        return max(0,box[2]-box[0])*max(0,box[3]-box[1])
    intersection = area([max(a[0],b[0]),max(a[1],b[1]),min(a[2],b[2]),min(a[3],b[3])])
    return intersection/(area(a)+area(b)-intersection)


def replay(folder):
    comparisons = []
    total = images = public = 0
    for file in sorted(Path("library/plates").glob("2612.*.md.json")):
        manifest = json.loads(file.read_bytes())
        report = manifest["report"]
        md = (Path('library/reports')/report).read_text()
        edition = report.split('-')[0]
        pid, version = edition.split("v")
        raw = (folder/(edition+".pdf")).read_bytes()
        assert sha256(raw).hexdigest() == manifest['pdf'], edition
        assert sha256(md.encode()).hexdigest()[:16] == report.split('-')[1][:16], report
        credit = verify(raw,pid,int(version))
        assert credit.get('license') == manifest.get('license'), edition
        choices = select(captions(raw), md, edition)
        for (c,role,n), v in zip(choices,manifest["plates"],strict=True):
            assert (c.code,c.page,role,n) == (v["code"],v["page"],v["role"],v["n"]), (edition,c.code)
            box = crop(c,raster(raw,c.page))
            assert (box is None) == ((edition,c.code) in SKIP), (edition,c.code,box)
            total += 1
            if box:
                images += 1
                if credit:
                    assert v["box"] == box
                    public += 1
                if expected := HAND.get(edition,{}).get(c.code):
                    comparisons.append(iou(expected,box))
            print(edition,c.code,c.page,box,flush=True)
    assert len(comparisons) == 7 and min(comparisons) > .95
    print("Candidates",total,"local",images,"public",public,"manual IoU range",min(comparisons),max(comparisons))


if __name__ == '__main__':
    parser = ArgumentParser()
    parser.add_argument("directory",type=Path)
    replay(parser.parse_args().directory)
