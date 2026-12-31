# SPDX-FileCopyrightText: 2026 Suhail Khan and Tooba Iftikhar
# SPDX-License-Identifier: GPL-2.0-or-later
"""Waits for answers from the network."""

_waiting = {}


def when_done(reply, handle):
    """Call handle() when the reply is there, and keep both alive until then.

    A reply and the function that uses it point at each other. Python would throw such a
    pair away while QGIS is still waiting, and QGIS would then call a deleted function.
    """
    key = id(reply)

    def finished():
        kept = _waiting.pop(key, None)
        handle()
        del kept

    _waiting[key] = (reply, finished)
    reply.finished.connect(finished)
