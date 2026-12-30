"""Dialog: which episode ordering is a release numbered by?"""
from __future__ import annotations

from PySide6.QtWidgets import (QButtonGroup, QDialog, QDialogButtonBox, QGridLayout, QHBoxLayout, QLabel,
                               QRadioButton, QVBoxLayout, QWidget)

from .i18n import tr
from .importer import OrderingChoice, OrderingExample
from .look import plex_pill, setting_text
from .parse import episode_numbers
from .plan import PlexSetting


def change(e: OrderingExample) -> str:
    """What becomes of the number: "Folge 02 wird Folge 03" - with the season only if that changes too."""
    old, new = episode_numbers(e.code), episode_numbers(e.new_code) if e.new_code else None
    if not e.title or not new:
        return tr("{old} <b>bitte prüfen</b>", old=e.code)
    if old[0] == new[0]:
        a, b = (tr("Folge {n}", n=f"{x[1][0]:02d}") for x in (old, new))
    else:
        a, b = e.code, e.new_code
    return tr("{old} bleibt <b>{new}</b>", old=a, new=b) if old == new else tr("{old} wird <b>{new}</b>", old=a, new=b)


class _Files(QWidget):
    """What becomes of the first files under a choice; a click anywhere picks it."""

    def __init__(self, examples: list[OrderingExample], more: int, button: QRadioButton):
        super().__init__()
        self.button = button
        grid = QGridLayout(self)
        grid.setContentsMargins(28, 0, 0, 0)
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(3)
        for row, e in enumerate(examples):
            if not e.title:
                hint = tr("gibt es in dieser Reihenfolge nicht")
            elif not e.new_code:
                hint = tr("fehlt in der Reihenfolge von Plex")
            else:
                hint = tr("schon in der Bibliothek") if e.exists else ""
            warn = QLabel(hint)
            warn.setStyleSheet("color: #d29922")
            grid.addWidget(QLabel(change(e)), row, 0)
            grid.addWidget(QLabel(f"„{e.title}“" if e.title else ""), row, 1)
            grid.addWidget(warn, row, 2)
        if more > 0:
            rest = QLabel(tr("… und {n} weitere", n=more))
            rest.setStyleSheet("color: gray")
            grid.addWidget(rest, len(examples), 0, 1, 3)
        grid.setColumnStretch(3, 1)

    def mousePressEvent(self, event) -> None:
        self.button.setChecked(True)


class OrderingDialog(QDialog):
    """Asks what is in the files, by showing what each answer does to their numbers. The new numbers always
    follow the ordering set in Plex, so no wording like "same as in Plex": that is true for every answer."""

    def __init__(self, show: str, setting: PlexSetting | None, count: int, choices: list[OrderingChoice],
                 current: str | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Reihenfolge des Releases"))
        self.setMinimumWidth(640)
        self.choices = choices
        lay = QVBoxLayout(self)
        lay.setSpacing(6)
        if setting:
            row = QHBoxLayout()
            row.addWidget(QLabel(tr("In Plex ist für „{show}“ eingestellt:", show=setting.show or show)))
            pill = plex_pill()
            pill.setText(setting_text(setting))
            row.addWidget(pill)
            row.addStretch()
            lay.addLayout(row)
            lay.addSpacing(6)
        ask = QLabel(tr("Nimm die Auswahl, bei der die Titel zu den Dateien passen. Im Zweifel vorher eine Folge kurz "
                        "ansehen."))
        ask.setWordWrap(True)
        lay.addWidget(ask)
        self.group = QButtonGroup(self)
        for i, c in enumerate(choices):
            lay.addSpacing(12)
            button = QRadioButton(tr("Nummern so lassen") if c.own else tr("Nummern ändern"))
            font = button.font()
            font.setBold(True)
            button.setFont(font)
            files = _Files(c.examples, count - len(c.examples), button)
            for w in (button, files):
                w.setToolTip(tr("Release zählt nach: {orderings}", orderings=", ".join(c.labels)))
            self.group.addButton(button, i)
            lay.addWidget(button)
            lay.addWidget(files)
        start = next((i for i, c in enumerate(choices) if c.ordering == current), 0)  # likeliest comes first
        self.group.button(start).setChecked(True)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText(tr("Für {n} Dateien übernehmen", n=count))
        buttons.button(QDialogButtonBox.Cancel).setText(tr("Abbrechen"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addSpacing(10)
        lay.addWidget(buttons)

    def ordering(self) -> str:
        return self.choices[self.group.checkedId()].ordering
