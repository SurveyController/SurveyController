from __future__ import annotations

from PySide6.QtCore import QAbstractAnimation
from PySide6.QtWidgets import QApplication, QWidget
from qfluentwidgets import IndeterminateProgressRing

import software.ui.helpers.qfluent_compat as qfluent_compat
from software.ui.widgets.ratio_slider import RatioSlider


def test_progress_ring_and_mask_dialog_parent(qtbot, monkeypatch) -> None:
    window = QWidget()
    window.resize(240, 120)
    ring = IndeterminateProgressRing(window, start=False)
    child = QWidget(window)
    qtbot.addWidget(window)
    window.show()

    qfluent_compat.set_indeterminate_progress_ring_active(ring, True)
    assert ring.isVisible() and ring.aniGroup.state() == QAbstractAnimation.State.Running
    qfluent_compat.set_indeterminate_progress_ring_active(ring, False)
    assert not ring.isVisible() and ring.aniGroup.state() == QAbstractAnimation.State.Stopped
    assert ring.property("surveycontroller_active") is False

    assert qfluent_compat.resolve_mask_dialog_parent(child) is window
    monkeypatch.setattr(QApplication, "activeWindow", lambda: window)
    assert qfluent_compat.resolve_mask_dialog_parent(None) is window


def test_ratio_slider_preserves_proportional_rounding(qtbot) -> None:
    slider = RatioSlider({"wechat": "微信", "mobile": "手机", "pc": "电脑"})
    qtbot.addWidget(slider)
    slider.setValues({"wechat": 56, "mobile": 14, "pc": 30})
    changes = []
    slider.valueChanged.connect(changes.append)

    slider.sliders["wechat"].setValue(78)

    expected = {"wechat": 78, "mobile": 8, "pc": 14}
    assert slider.getValues() == expected
    assert changes == [expected]
    assert {key: label.text() for key, label in slider.value_labels.items()} == {
        key: f"{value}%" for key, value in expected.items()
    }
