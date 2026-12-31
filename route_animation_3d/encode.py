# SPDX-FileCopyrightText: 2026 Suhail Khan and Tooba Iftikhar
# SPDX-License-Identifier: GPL-2.0-or-later
"""Turns pictures into a file: MP4 through FFmpeg, AVI, PNG files or a PowerPoint slide."""

import glob
import os
import shutil
import tempfile

from qgis.core import QgsApplication, QgsSettings
from qgis.PyQt.QtCore import QBuffer, QByteArray, QIODevice, QProcess
from qgis.PyQt.QtGui import QImage

from .core.containers import AviWriter, write_pptx

FFMPEG_KEY = "route_animation_3d/ffmpeg"
# Best first. h264_mf is part of Windows, the last two are in every build.
ENCODERS = (
    ("libx264", ["-preset", "faster", "-crf", "18"]),
    ("h264_videotoolbox", ["-b:v", "14M"]),
    ("h264_mf", ["-b:v", "14M"]),
    ("libopenh264", ["-b:v", "14M"]),
    ("mpeg4", ["-q:v", "2"]),
)


class EncodeError(Exception):
    """The file could not be written. The message says why."""


def _on_path(name):
    """Like shutil.which, which on Windows also takes a program from the current folder."""
    folders = (f.strip('"') for f in os.environ.get("PATH", "").split(os.pathsep))
    return [os.path.join(folder, name) for folder in folders]


def find_ffmpeg():
    """Path of FFmpeg: the one chosen in the panel, on the PATH, or in a usual place."""
    name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    chosen = QgsSettings().value(FFMPEG_KEY, "", str)
    places = [chosen, *_on_path(name)]
    places.append(os.path.join(QgsApplication.prefixPath(), "..", "..", "bin", name))
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA", "")
        programs = os.environ.get("ProgramFiles", "")
        places += [
            os.path.join(local, "Microsoft", "WinGet", "Links", name),
            os.path.join(programs, "ffmpeg", "bin", name),
        ]
        # QGIS starts with a PATH of its own, so the place where WinGet unpacks it is needed.
        packages = os.path.join(glob.escape(local), "Microsoft", "WinGet", "Packages")
        places += sorted(glob.glob(os.path.join(packages, "*FFmpeg*", "ffmpeg-*", "bin", name)))
    else:
        places += ["/usr/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/opt/homebrew/bin/ffmpeg"]
    return next((os.path.normpath(p) for p in places if os.path.isabs(p) and os.path.isfile(p)), "")


def _run(program, arguments, milliseconds=15000):
    process = QProcess()
    process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
    process.start(program, arguments)
    if not process.waitForFinished(milliseconds):
        process.kill()
        process.waitForFinished(1000)
        return ""
    return bytes(process.readAll()).decode("utf-8", "replace")


def jpeg_bytes(image, quality=92):
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.convertToFormat(QImage.Format.Format_RGB888).save(buffer, "JPG", quality)
    buffer.close()
    return bytes(data)


class FfmpegEncoder:
    def __init__(self, path, width, height, fps, ffmpeg=None):
        self.path, self.size = path, (width, height)
        program = ffmpeg or find_ffmpeg()
        if not program:
            raise EncodeError("FFmpeg was not found.")
        known = _run(program, ["-hide_banner", "-encoders"])
        encoder = next((e for e in ENCODERS if " %s " % e[0] in known), None)
        if encoder is None:
            raise EncodeError("This FFmpeg cannot write MP4 video.")
        self.process = QProcess()
        self.process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.log = b""
        self.process.start(
            program,
            ["-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgra"]
            + ["-s", "%dx%d" % (width, height), "-r", str(fps), "-i", "-", "-an"]
            + ["-c:v", encoder[0], *encoder[1], "-pix_fmt", "yuv420p"]
            + ["-movflags", "+faststart", path],
        )
        if not self.process.waitForStarted(10000):
            raise EncodeError("FFmpeg did not start: " + self.process.errorString())

    def write(self, image):
        image = image.convertToFormat(QImage.Format.Format_RGB32)
        bits = image.constBits()
        bits.setsize(image.sizeInBytes())
        self.process.write(bytes(bits))
        # Do not let pictures pile up in memory when FFmpeg is slower than QGIS.
        while self.process.bytesToWrite() > 60_000_000:
            if not self.process.waitForBytesWritten(30000):
                break
        self._check()

    def _check(self):
        self.log += bytes(self.process.readAll())
        if self.process.state() == QProcess.ProcessState.NotRunning:
            raise EncodeError("FFmpeg stopped: " + self.log.decode("utf-8", "replace")[-400:])

    def close(self):
        while self.process.bytesToWrite() > 0:
            if not self.process.waitForBytesWritten(30000):
                break
        self.process.closeWriteChannel()
        self.process.waitForFinished(300000)
        self.log += bytes(self.process.readAll())
        if self.process.exitCode() != 0 or not os.path.isfile(self.path):
            raise EncodeError("FFmpeg failed: " + self.log.decode("utf-8", "replace")[-400:])

    def abort(self):
        self.process.kill()
        self.process.waitForFinished(3000)
        _remove(self.path)


class AviEncoder:
    def __init__(self, path, width, height, fps):
        self.path = path
        self.writer = AviWriter(path, width, height, fps)

    def write(self, image):
        self.writer.write(jpeg_bytes(image))

    def close(self):
        self.writer.close()

    def abort(self):
        self.writer.file.close()
        _remove(self.path)


class PngEncoder:
    """Numbered pictures next to the chosen name: flight_00001.png and so on."""

    def __init__(self, path, *_):
        self.base = os.path.splitext(path)[0]
        self.count = 0
        if os.path.exists(self.base + "_00001.png"):
            raise EncodeError("This folder already has pictures with that name. Choose another.")

    def write(self, image):
        self.count += 1
        if not image.save("%s_%05d.png" % (self.base, self.count)):
            raise EncodeError("A picture could not be saved in this folder.")

    def close(self):
        pass

    def abort(self):
        for i in range(1, self.count + 1):
            _remove("%s_%05d.png" % (self.base, i))


class SlideEncoder:
    """A PowerPoint file with the video on a slide. Uses AVI when there is no FFmpeg."""

    def __init__(self, path, width, height, fps, title=""):
        self.path, self.size, self.title = path, (width, height), title
        self.folder = tempfile.mkdtemp(prefix="route_animation_")
        self.poster = None
        if find_ffmpeg():
            self.video = os.path.join(self.folder, "video.mp4")
            self.encoder = FfmpegEncoder(self.video, width, height, fps)
        else:
            self.video = os.path.join(self.folder, "video.avi")
            self.encoder = AviEncoder(self.video, width, height, fps)

    def write(self, image):
        if self.poster is None:
            self.poster = jpeg_bytes(image)
        self.encoder.write(image)

    def close(self):
        try:
            self.encoder.close()
            write_pptx(self.path, self.video, self.poster, *self.size, self.title)
        finally:
            shutil.rmtree(self.folder, ignore_errors=True)

    def abort(self):
        self.encoder.abort()
        shutil.rmtree(self.folder, ignore_errors=True)


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass  # it was never written, or it is open in another program


def create(kind, path, width, height, fps, title=""):
    if kind == "mp4":
        return FfmpegEncoder(path, width, height, fps)
    if kind == "pptx":
        return SlideEncoder(path, width, height, fps, title)
    if kind == "avi":
        return AviEncoder(path, width, height, fps)
    return PngEncoder(path)
