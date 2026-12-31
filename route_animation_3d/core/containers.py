# SPDX-FileCopyrightText: 2026 Suhail Khan and Tooba Iftikhar
# SPDX-License-Identifier: GPL-2.0-or-later
"""Two file writers that need no other program: AVI with JPEG frames, and PowerPoint."""

import struct
import zipfile
from xml.sax.saxutils import escape  # nosec B406 - only builds text, parses nothing

MAX_AVI_BYTES = 1900 * 1024 * 1024


class AviWriter:
    """Motion JPEG in an AVI file, which Windows and PowerPoint play without extra codecs."""

    def __init__(self, path, width, height, fps):
        self.file = open(path, "wb")
        self.width, self.height, self.fps = width, height, fps
        self.index, self.largest = [], 0
        self._header(0)
        self.movi = self.file.tell()
        self.file.write(b"LIST\0\0\0\0movi")

    def _header(self, frames):
        def chunk(name, data):
            return name + struct.pack("<I", len(data)) + data

        main = struct.pack(
            "<14I",
            1000000 // self.fps,
            self.largest * self.fps,
            0,
            0x10,  # has an index
            frames,
            0,
            1,
            self.largest,
            self.width,
            self.height,
            0,
            0,
            0,
            0,
        )
        stream = b"vidsMJPG" + struct.pack(
            "<IHHIIIIIIIIHHHH",
            0,
            0,
            0,
            0,
            1,
            self.fps,
            0,
            frames,
            self.largest,
            0xFFFFFFFF,
            0,
            0,
            0,
            self.width,
            self.height,
        )
        picture = struct.pack(
            "<IiiHH4sIiiII",
            40,
            self.width,
            self.height,
            1,
            24,
            b"MJPG",
            self.width * self.height * 3,
            0,
            0,
            0,
            0,
        )
        strl = b"strl" + chunk(b"strh", stream) + chunk(b"strf", picture)
        hdrl = chunk(b"LIST", b"hdrl" + chunk(b"avih", main) + chunk(b"LIST", strl))
        self.file.write(b"RIFF\0\0\0\0AVI " + hdrl)

    def write(self, jpeg):
        if self.file.tell() + len(jpeg) > MAX_AVI_BYTES:
            raise OSError("The AVI file is full. Choose MP4 or a lower resolution.")
        self.index.append((self.file.tell() - self.movi - 8, len(jpeg)))
        self.largest = max(self.largest, len(jpeg))
        self.file.write(b"00dc" + struct.pack("<I", len(jpeg)) + jpeg + b"\0" * (len(jpeg) % 2))

    def close(self):
        file, end = self.file, self.file.tell()
        file.write(b"idx1" + struct.pack("<I", 16 * len(self.index)))
        for offset, size in self.index:
            file.write(b"00dc" + struct.pack("<III", 0x10, offset, size))
        total = file.tell()
        file.seek(self.movi + 4)
        file.write(struct.pack("<I", end - self.movi - 8))
        file.seek(0)
        self._header(len(self.index))
        file.seek(4)
        file.write(struct.pack("<I", total - 8))
        file.close()


_NS = (
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
    'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
)
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
_GROUP = (
    '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
    '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>'
    '<a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
)


def _relations(items):
    rows = "".join(
        '<Relationship Id="%s" Type="%s" Target="%s"/>' % (key, kind, target)
        for key, kind, target in items
    )
    space = "http://schemas.openxmlformats.org/package/2006/relationships"
    return _HEAD + '<Relationships xmlns="%s">%s</Relationships>' % (space, rows)


def _theme():
    colors = (
        ("dk1", "000000"),
        ("lt1", "FFFFFF"),
        ("dk2", "1F2937"),
        ("lt2", "E5E7EB"),
        ("accent1", "2563EB"),
        ("accent2", "DC2626"),
        ("accent3", "16A34A"),
        ("accent4", "D97706"),
        ("accent5", "7C3AED"),
        ("accent6", "0891B2"),
        ("hlink", "2563EB"),
        ("folHlink", "7C3AED"),
    )
    scheme = "".join('<a:%s><a:srgbClr val="%s"/></a:%s>' % (n, c, n) for n, c in colors)
    font = '<a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/>'
    fill = '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    line = '<a:ln w="9525">%s</a:ln>' % fill
    effect = "<a:effectStyle><a:effectLst/></a:effectStyle>"
    return (
        _HEAD
        + '<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="Plain">'
        + '<a:themeElements><a:clrScheme name="Plain">%s</a:clrScheme>' % scheme
        + '<a:fontScheme name="Plain"><a:majorFont>%s</a:majorFont>' % font
        + "<a:minorFont>%s</a:minorFont></a:fontScheme>" % font
        + '<a:fmtScheme name="Plain"><a:fillStyleLst>%s</a:fillStyleLst>' % (fill * 3)
        + "<a:lnStyleLst>%s</a:lnStyleLst>" % (line * 3)
        + "<a:effectStyleLst>%s</a:effectStyleLst>" % (effect * 3)
        + "<a:bgFillStyleLst>%s</a:bgFillStyleLst></a:fmtScheme>" % (fill * 3)
        + "</a:themeElements></a:theme>"
    )


def write_pptx(path, video_path, poster_jpeg, width, height, title=""):
    """A widescreen presentation with one slide whose video plays by itself."""
    slide_w, slide_h = 12192000, 6858000
    scale = min(slide_w / width, slide_h / height)
    w, h = int(width * scale), int(height * scale)
    x, y = (slide_w - w) // 2, (slide_h - h) // 2
    title = "".join(c for c in title if c.isprintable())  # XML allows no control characters
    name = escape(title or "Route animation", {'"': "&quot;"})
    extension = video_path.rsplit(".", 1)[-1].lower()
    mime = {"mp4": "video/mp4", "avi": "video/x-msvideo"}[extension]
    media = "../media/video1." + extension
    play = (
        '<p:timing><p:tnLst><p:par><p:cTn id="1" dur="indefinite" restart="never" '
        'nodeType="tmRoot"><p:childTnLst>'
        '<p:seq concurrent="1" nextAc="seek"><p:cTn id="2" dur="indefinite" nodeType="mainSeq">'
        '<p:childTnLst><p:par><p:cTn id="3" fill="hold"><p:stCondLst><p:cond delay="indefinite"/>'
        '<p:cond evt="onBegin" delay="0"><p:tn val="2"/></p:cond></p:stCondLst><p:childTnLst>'
        '<p:par><p:cTn id="4" fill="hold"><p:stCondLst><p:cond delay="0"/></p:stCondLst>'
        '<p:childTnLst><p:par><p:cTn id="5" presetID="1" presetClass="mediacall" presetSubtype="0" '
        'fill="hold" nodeType="afterEffect"><p:stCondLst><p:cond delay="0"/></p:stCondLst>'
        '<p:childTnLst><p:cmd type="call" cmd="playFrom(0.0)"><p:cBhvr><p:cTn id="6" dur="1" '
        'fill="hold"/><p:tgtEl><p:spTgt spid="2"/></p:tgtEl></p:cBhvr></p:cmd></p:childTnLst>'
        "</p:cTn></p:par></p:childTnLst></p:cTn></p:par></p:childTnLst></p:cTn></p:par>"
        '</p:childTnLst></p:cTn><p:prevCondLst><p:cond evt="onPrev" delay="0"><p:tgtEl><p:sldTgt/>'
        '</p:tgtEl></p:cond></p:prevCondLst><p:nextCondLst><p:cond evt="onNext" delay="0"><p:tgtEl>'
        "<p:sldTgt/></p:tgtEl></p:cond></p:nextCondLst></p:seq>"
        '<p:video><p:cMediaNode vol="80000"><p:cTn id="7" fill="hold" display="0"><p:stCondLst>'
        '<p:cond delay="indefinite"/></p:stCondLst></p:cTn><p:tgtEl><p:spTgt spid="2"/></p:tgtEl>'
        "</p:cMediaNode></p:video></p:childTnLst></p:cTn></p:par></p:tnLst></p:timing>"
    )
    slide = (
        _HEAD
        + "<p:sld %s><p:cSld><p:bg><p:bgPr><a:solidFill>" % _NS
        + '<a:srgbClr val="000000"/></a:solidFill><a:effectLst/></p:bgPr></p:bg>'
        + "<p:spTree>%s<p:pic><p:nvPicPr>" % _GROUP
        + '<p:cNvPr id="2" name="%s"><a:hlinkClick r:id="" action="ppaction://media"/>' % name
        + '</p:cNvPr><p:cNvPicPr><a:picLocks noChangeAspect="1"/></p:cNvPicPr><p:nvPr>'
        + '<a:videoFile r:link="rId2"/><p:extLst>'
        + '<p:ext uri="{DAA4B4D4-6D71-4841-9C94-3DE7FCFB9230}"><p14:media '
        + 'xmlns:p14="http://schemas.microsoft.com/office/powerpoint/2010/main" r:embed="rId3"/>'
        + '</p:ext></p:extLst></p:nvPr></p:nvPicPr><p:blipFill><a:blip r:embed="rId4"/>'
        + "<a:stretch><a:fillRect/></a:stretch></p:blipFill><p:spPr><a:xfrm>"
        + '<a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></a:xfrm>' % (x, y, w, h)
        + '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic></p:spTree></p:cSld>'
        + "<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>%s</p:sld>" % play
    )
    layout = (
        _HEAD
        + '<p:sldLayout %s type="blank"><p:cSld name="Blank"><p:spTree>%s</p:spTree></p:cSld>'
        % (_NS, _GROUP)
        + "<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>"
    )
    mapping = "".join('accent%d="accent%d" ' % (i, i) for i in range(1, 7))
    master = (
        _HEAD
        + '<p:sldMaster %s><p:cSld><p:bg><p:bgRef idx="1001">' % _NS
        + '<a:schemeClr val="bg1"/></p:bgRef></p:bg><p:spTree>%s</p:spTree></p:cSld>' % _GROUP
        + '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" %s' % mapping
        + 'hlink="hlink" folHlink="folHlink"/><p:sldLayoutIdLst>'
        + '<p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst></p:sldMaster>'
    )
    presentation = (
        _HEAD
        + "<p:presentation %s><p:sldMasterIdLst>" % _NS
        + '<p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst><p:sldIdLst>'
        + '<p:sldId id="256" r:id="rId2"/></p:sldIdLst><p:sldSz cx="%d" cy="%d"/>'
        % (slide_w, slide_h)
        + '<p:notesSz cx="6858000" cy="9144000"/></p:presentation>'
    )
    base = "application/vnd.openxmlformats-officedocument."
    types = (
        _HEAD
        + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        + '<Default Extension="rels" '
        + 'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        + '<Default Extension="xml" ContentType="application/xml"/>'
        + '<Default Extension="jpeg" ContentType="image/jpeg"/>'
        + '<Default Extension="%s" ContentType="%s"/>' % (extension, mime)
        + "".join(
            '<Override PartName="/ppt/%s.xml" ContentType="%s+xml"/>' % (part, base + kind)
            for part, kind in (
                ("presentation", "presentationml.presentation.main"),
                ("slides/slide1", "presentationml.slide"),
                ("slideLayouts/slideLayout1", "presentationml.slideLayout"),
                ("slideMasters/slideMaster1", "presentationml.slideMaster"),
                ("theme/theme1", "theme"),
            )
        )
        + "</Types>"
    )
    ms_media = "http://schemas.microsoft.com/office/2007/relationships/media"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as out:
        out.writestr("[Content_Types].xml", types)
        out.writestr(
            "_rels/.rels", _relations([("rId1", _REL + "officeDocument", "ppt/presentation.xml")])
        )
        out.writestr("ppt/presentation.xml", presentation)
        out.writestr(
            "ppt/_rels/presentation.xml.rels",
            _relations(
                [
                    ("rId1", _REL + "slideMaster", "slideMasters/slideMaster1.xml"),
                    ("rId2", _REL + "slide", "slides/slide1.xml"),
                    ("rId3", _REL + "theme", "theme/theme1.xml"),
                ]
            ),
        )
        out.writestr("ppt/slides/slide1.xml", slide)
        out.writestr(
            "ppt/slides/_rels/slide1.xml.rels",
            _relations(
                [
                    ("rId1", _REL + "slideLayout", "../slideLayouts/slideLayout1.xml"),
                    ("rId2", _REL + "video", media),
                    ("rId3", ms_media, media),
                    ("rId4", _REL + "image", "../media/image1.jpeg"),
                ]
            ),
        )
        out.writestr("ppt/slideLayouts/slideLayout1.xml", layout)
        out.writestr(
            "ppt/slideLayouts/_rels/slideLayout1.xml.rels",
            _relations([("rId1", _REL + "slideMaster", "../slideMasters/slideMaster1.xml")]),
        )
        out.writestr("ppt/slideMasters/slideMaster1.xml", master)
        out.writestr(
            "ppt/slideMasters/_rels/slideMaster1.xml.rels",
            _relations(
                [
                    ("rId1", _REL + "slideLayout", "../slideLayouts/slideLayout1.xml"),
                    ("rId2", _REL + "theme", "../theme/theme1.xml"),
                ]
            ),
        )
        out.writestr("ppt/theme/theme1.xml", _theme())
        out.writestr("ppt/media/image1.jpeg", poster_jpeg, zipfile.ZIP_STORED)
        out.write(video_path, "ppt/media/video1." + extension, zipfile.ZIP_STORED)
