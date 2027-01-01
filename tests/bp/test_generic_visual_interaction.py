"""Decorative tile-only viewport regression tests."""
import hashlib
import time
import threading
import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from boardphase.mesh_panel import MeshPanel
from boardphase.render_feedback import PreviewState
from boardphase.visual_demo import create_panel

def wait(app, pred, timeout=15):
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        app.processEvents()
        if pred(): return
        time.sleep(.005)
    assert pred()

def current(app,m):
    wait(app,lambda:m.preview_status().state is PreviewState.CURRENT)

def image_sha(m):
    return hashlib.sha256(m._frame.constBits()).hexdigest()

@pytest.fixture
def active(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM","offscreen")
    monkeypatch.setenv("BOARDPHASE_EXPERIMENTAL_VIEW_INTERACTION","1")
    monkeypatch.setenv("BOARDPHASE_EXPERIMENTAL_RASTER","0")
    app=QApplication.instance() or QApplication([])
    m=create_panel()
    m.show()
    try:
        m.activateWindow()
        m.setFocus()
        current(app,m)
        yield app,m
    finally:
        m.shutdown();m.close();app.processEvents()

def test_real_keyboard_controls_and_shortcuts(active):
    app,m=active
    assert m.focusPolicy()==Qt.FocusPolicy.StrongFocus
    assert "方向键旋转" in m.accessibleDescription()
    initial=image_sha(m)
    QTest.keyClick(m,Qt.Key.Key_S,Qt.KeyboardModifier.ControlModifier)
    app.processEvents()
    assert m._reviewed_view is not None
    QTest.keyClick(m,Qt.Key.Key_Right)
    QTest.keyClick(m,Qt.Key.Key_Up)
    QTest.keyClick(m,Qt.Key.Key_Plus)
    current(app,m)
    assert (m.yaw,m.pitch,m.zoom)==(25.,63.,1.15)
    assert image_sha(m)!=initial
    QTest.keyClick(m,Qt.Key.Key_R,Qt.KeyboardModifier.ControlModifier)
    current(app,m)
    assert image_sha(m)==initial
    QTest.keyClick(m,Qt.Key.Key_Left)
    QTest.keyClick(m,Qt.Key.Key_Home)
    current(app,m)
    assert image_sha(m)==initial

def test_input_owner_and_geometry_are_detached(active):
    app,m=active
    raw=[([[0,0,0],[1,0,0],[0,0,1]],[88,98,210,255]),
         ([[1.2,0,0],[2,0,0],[1.2,0,.6]],[180,60,55,255])]
    names=["left tile","right tile"]
    m.set_faces(raw,names)
    current(app,m)
    before=image_sha(m)
    geom=m.geometry.copy()
    source=m.faces
    raw[0][0][0][0]=987.
    raw[0][1][0]=14
    raw.clear()
    names.clear()
    assert m.faces==source and len(m.faces)==2 and np.array_equal(m.geometry,geom)
    with pytest.raises(ValueError):
        m.geometry[0,0,0]=999
    with pytest.raises(ValueError):
        m.colors[0,0]=0
    m._request_frame()
    current(app,m)
    assert image_sha(m)==before
    assert m.highlight_refs("left tile")==["left tile"]
    with pytest.raises(ValueError):
        m.colors[0,0]=0
    current(app,m)
    assert image_sha(m)!=before

@pytest.mark.parametrize("faces,owners",[
    ([],None),
    ([(((0,0,0),(1,0,0),(0,0,float("nan"))),(1,2,3,255))],None),
    ([(((0,0,0),(1,0,0),(0,0,1)),(-1,2,3,255))],None),
    ([(((0,0,0),(1,0,0),(0,0,1)),(1.5,2,3,255))],None),
    ([(((0,0,0),(1,0,0),(0,0,1)),(1,2,3))],None),
    ([(((0,0,0),(0,0,0),(0,0,0)),(1,2,3,255))],None),
    ([(((0,0,0),(1,0,0)),(1,2,3,255))],None),
    ([(((0,0,0),(1,0,0),(0,0,1)),(1,2,3,255))],[1]),
    ([(((0,0,0),(1,0,0),(0,0,1)),(1,2,3,255))],[]),
])
def test_invalid_new_input_keeps_confirmed_review(active,faces,owners):
    app,m=active
    assert m.mark_reviewed_view()
    before=(m.faces,m._scene,m._generation,image_sha(m),m._reviewed_view)
    with pytest.raises(ValueError):
        m.set_faces(faces,owners)
    assert (m.faces,m._scene,m._generation,image_sha(m),m._reviewed_view)==before
    assert m.preview_status().state is PreviewState.CURRENT
    with pytest.raises(ValueError):
        m.highlight_refs([["invalid"]])
    assert image_sha(m)==before[3]

def test_burst_keyboard_updates_are_bounded_and_fresh(active,monkeypatch):
    from boardphase import mesh_panel as mp
    app,m=active
    entered=threading.Event();release=threading.Event()
    original=mp.rasterize
    calls=[]
    def raster(*a):
        calls.append(1)
        if len(calls)==1:
            entered.set()
            assert release.wait(10)
        return original(*a)
    monkeypatch.setattr(mp,"rasterize",raster)
    assert m.mark_reviewed_view()
    saved=image_sha(m)
    QTest.keyClick(m,Qt.Key.Key_Right)
    wait(app,entered.is_set)
    try:
        for _ in range(300):
            QTest.keyClick(m,Qt.Key.Key_Right)
        for i in range(100):
            m.highlight_refs(["left tile"] if i%2==0 else ["right tile"])
        # A fresh request supersedes every earlier pose/selection.
        m.restore_reviewed_view()
        assert m._active is not None and m._pending
        assert m.preview_status().state is PreviewState.PENDING
    finally:
        release.set()
    current(app,m)
    assert image_sha(m)==saved and m.highlighted==set()
    assert len(calls)==2
    assert len(m.frame_feedback())<=64
    assert any(r.disposition.value=="obsolete_scene" for r in m.frame_feedback())
    print("burst physical frames",len(calls),"requested interactions",401)

def test_old_opt_in_stays_without_new_shortcuts(monkeypatch):
    monkeypatch.delenv("BOARDPHASE_EXPERIMENTAL_VIEW_INTERACTION",raising=False)
    monkeypatch.setenv("BOARDPHASE_EXPERIMENTAL_VIEW_REVIEW","1")
    app=QApplication.instance() or QApplication([])
    m=create_panel()
    try:
        current(app,m)
        assert all(a.shortcut().isEmpty() for a in m.actions())
        old=m.yaw
        QTest.keyClick(m,Qt.Key.Key_Right)
        assert m.yaw==old
    finally:
        m.shutdown();m.close();app.processEvents()
