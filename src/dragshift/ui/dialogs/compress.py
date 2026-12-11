"""The Custom compress dialog (PRD §8.6, FR-4.3): how much smaller in %, a target size in MB
or a quality, plus an estimate line.

It only collects params: the App submits the job when it is accepted.

UI-process module: it must never import an engine library (CONTRIBUTING.md rule 2).
"""

from collections.abc import Sequence
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QDoubleSpinBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QRadioButton,
    QSlider,
    QSpinBox,
)

from dragshift.engine.presets import MB, mb_text
from dragshift.ui.dialogs.base_glass import GlassDialog, primary_button, secondary_button
from dragshift.ui.job_toasts import size_of
from dragshift.ui.theme import Theme

DEFAULT_PCT = 50
DEFAULT_MB = 10.0
DEFAULT_QUALITY = 75


def _sizes(paths: Sequence[Path]) -> list[int]:
    sizes = []
    for path in paths:
        try:
            sizes.append(size_of(path))
        except OSError:
            sizes.append(0)  # gone since the drop: the job reports it
    return sizes


class CompressDialog(GlassDialog):
    """``params()`` is ``{"reduce_pct": n}``, ``{"target_mb": x}`` or ``{"quality": q}``."""

    def __init__(self, paths: Sequence[Path], theme: Theme) -> None:
        super().__init__("Custom compress", theme)
        self._sizes = _sizes(paths)
        self._size = sum(self._sizes)

        self.by_pct = QRadioButton("Reduce by")
        self.by_size = QRadioButton("Target size")
        self.by_quality = QRadioButton("Quality")
        modes = QButtonGroup(self)
        for mode in (self.by_pct, self.by_size, self.by_quality):
            modes.addButton(mode)
        self.by_pct.setChecked(True)

        self.pct = QSpinBox()
        self.pct.setRange(1, 99)
        self.pct.setSuffix(" %")
        self.pct.setValue(DEFAULT_PCT)

        self.target = QDoubleSpinBox()
        self.target.setRange(0.1, 4000)
        self.target.setDecimals(1)
        self.target.setSuffix(" MB")
        largest = max(self._sizes, default=0) / MB
        self.target.setValue(min(DEFAULT_MB, round(largest / 2, 1)) if largest else DEFAULT_MB)

        self.quality = QSlider(Qt.Orientation.Horizontal)
        self.quality.setRange(1, 100)
        self.quality.setValue(DEFAULT_QUALITY)
        self.quality_value = QLabel()

        self.estimate = QLabel()
        cancel, compress = secondary_button("Cancel"), primary_button("Compress")
        cancel.clicked.connect(self.reject)
        compress.clicked.connect(self.accept)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(cancel)
        buttons.addWidget(compress)

        grid = QGridLayout()
        grid.addWidget(self.by_pct, 0, 0)
        grid.addWidget(self.pct, 0, 1, 1, 2)
        grid.addWidget(self.by_size, 1, 0)
        grid.addWidget(self.target, 1, 1, 1, 2)
        grid.addWidget(self.by_quality, 2, 0)
        grid.addWidget(self.quality, 2, 1)
        grid.addWidget(self.quality_value, 2, 2)
        self.body.addLayout(grid)
        self.body.addWidget(self.estimate)
        self.body.addLayout(buttons)

        signals = (
            self.by_pct.toggled,
            self.by_size.toggled,
            self.pct.valueChanged,
            self.target.valueChanged,
            self.quality.valueChanged,
        )
        for signal in signals:
            signal.connect(self._update)
        self._update()

    def params(self) -> dict:
        if self.by_pct.isChecked():
            return {"reduce_pct": self.pct.value()}
        if self.by_size.isChecked():
            return {"target_mb": self.target.value()}
        return {"quality": self.quality.value()}

    def _update(self) -> None:
        self.pct.setEnabled(self.by_pct.isChecked())
        self.target.setEnabled(self.by_size.isChecked())
        self.quality.setEnabled(self.by_quality.isChecked())
        self.quality_value.setText(str(self.quality.value()))
        self.estimate.setText(self.estimate_text())

    def estimate_text(self) -> str:
        n = len(self._sizes)
        now = f"{n} files, {mb_text(self._size)}" if n > 1 else mb_text(self._size)
        if self.by_quality.isChecked():
            return f"Now {now}. Lower quality gives a smaller file."
        if self.by_pct.isChecked():
            pct = self.pct.value()
            after = sum(size * (100 - pct) // 100 for size in self._sizes)
            return f"Now {now} → at most {mb_text(after)} (−{pct} %)"
        goal = int(self.target.value() * MB)
        if all(size <= goal for size in self._sizes):
            return f"Now {now}: already under {mb_text(goal)}"
        per_file = " each" if n > 1 else ""
        # Each file is brought down to the goal on its own; one under it stays about as it is.
        after = sum(min(size, goal) for size in self._sizes)
        return f"Now {now} → at most {mb_text(goal)}{per_file} (−{1 - after / self._size:.0%})"
