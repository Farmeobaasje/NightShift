"""Isolated Qt Quick lifecycle probe. Only run inside the controller's Docker image."""
import base64
import hashlib
import json
from pathlib import Path
import sys
import time

from PyQt5.QtCore import QBuffer, QIODevice, QPointF, QUrl, Qt, qVersion
from PyQt5.QtGui import QGuiApplication
from PyQt5.QtQuick import QQuickView
from PyQt5.QtTest import QTest


def screenshot(view):
    image = view.grabWindow()
    if image.isNull():
        raise ValueError('Geen Qt-beeld')
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    if not image.save(buf, 'PNG'):
        raise ValueError('Geen PNG')
    return bytes(buf.data())


def sha(data):
    return hashlib.sha256(data).hexdigest()


def targets(node):
    if not node.isVisible() or not node.isEnabled() or node.opacity() <= 0:
        return
    if node.inherits('QQuickMouseArea') or node.inherits('QQuickAbstractButton'):
        parent = node
        while parent is not None and not parent.objectName():
            parent = parent.parentItem()
        if parent is not None:
            yield parent.objectName(), node
    for child in node.childItems():
        yield from targets(child)


def point(root, name):
    hits = [obj for key, obj in targets(root) if key == name]
    if len(hits) != 1:
        raise ValueError('Geen uniek zichtbaar besturingselement voor ' + name)
    obj = hits[0]
    return obj.mapToScene(QPointF(obj.width()/2, obj.height()/2)).toPoint()


def run(options):
    path = Path(options['entry']).resolve(strict=True)
    view = QQuickView()
    view.setResizeMode(QQuickView.SizeViewToRootObject)
    report = dict(qt=qVersion(), sha256=sha(path.read_bytes()), steps=[], closed=False)
    try:
        view.setSource(QUrl.fromLocalFile(str(path)))
        if view.status() != QQuickView.Ready:
            raise ValueError(' '.join(err.toString() for err in view.errors()))
        view.show()
        if not QTest.qWaitForWindowExposed(view, 4000):
            raise ValueError('Qt-venster niet zichtbaar')
        root = view.rootObject()
        QTest.qWait(250)
        report.update(width=view.width(), height=view.height(), loaded=True)
        plan = options.get('targets') or list(dict.fromkeys(key for key, _ in targets(root)))
        if not plan or len(plan) > 16:
            raise ValueError('Geef 1–16 unieke aanraakdoelen via objectName op')
        first = screenshot(view)
        report['before'] = base64.b64encode(first).decode()
        report['initial'] = sha(first)
        for name in plan:
            pos = point(root, name)
            if not view.contentItem().contains(QPointF(pos)):
                raise ValueError('Doel ligt buiten beeld')
            old = sha(screenshot(view))
            QTest.qWait(80)
            if sha(screenshot(view)) != old:
                raise ValueError('Scherm was niet stabiel voor invoer')
            start = time.monotonic()
            QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, pos)
            frames = []
            while time.monotonic()-start < 2:
                QTest.qWait(25)
                data = screenshot(view)
                current = sha(data)
                ms = round((time.monotonic()-start)*1000)
                if not frames or frames[-1]['sha256'] != current:
                    frames.append(dict(ms=ms, sha256=current))
                if ms >= 350 and ms - frames[-1]['ms'] >= 150:
                    break
            else:
                raise ValueError('Geen stabiele eindtoestand')
            report['steps'].append(dict(target=name, x=pos.x(), y=pos.y(), before=old,
                after=current, changed=old != current, frames=frames))
        report['after'] = base64.b64encode(data).decode()
        report['final'] = current
    finally:
        view.close()
        QTest.qWait(60)
        report['closed'] = not any(w.isVisible() for w in QGuiApplication.allWindows())
    return report


if __name__ == '__main__':
    app = QGuiApplication([])
    app.setQuitOnLastWindowClosed(False)
    print(json.dumps(run(json.loads(sys.argv[1])), separators=(',', ':')))
