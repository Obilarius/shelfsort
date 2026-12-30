"""Dialog: which episode ordering is a release numbered by?"""
from __future__ import annotations

from PySide6.QtWidgets import QButtonGroup, QDialog, QDialogButtonBox, QLabel, QRadioButton, QVBoxLayout

from .i18n import tr
from .importer import OrderingChoice


class OrderingDialog(QDialog):
    """One radio button per reading, with the episodes the first numbers would be."""

    def __init__(self, show: str, count: int, choices: list[OrderingChoice], current: str | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Reihenfolge des Releases"))
        self.setMinimumWidth(620)
        self.choices = choices
        intro = QLabel(tr("Die Folgennummern von „{show}“ bedeuten je nach Reihenfolge andere Folgen. Welche Folgen sind "
                          "in den Dateien? Im Zweifel vorher eine kurz ansehen. Die Auswahl gilt für {n} Dateien dieses "
                          "Releases.", show=show, n=count))
        intro.setWordWrap(True)
        lay = QVBoxLayout(self)
        lay.setSpacing(6)
        lay.addWidget(intro)
        self.group = QButtonGroup(self)
        for i, c in enumerate(choices):
            lay.addSpacing(8)
            button = QRadioButton("  ·  ".join(
                tr("{code} = „{title}“", code=r.code, title=r.title) if r.title
                else tr("{code} gibt es nicht", code=r.code) for r in c.examples))
            self.group.addButton(button, i)
            lay.addWidget(button)
            text = ", ".join(c.labels)
            hint = QLabel(tr("{orderings} – wie in Plex, Nummern bleiben", orderings=text) if c.own else text)
            hint.setWordWrap(True)
            hint.setStyleSheet("color: gray; margin-left: 24px")
            lay.addWidget(hint)
        # the dialog is opened because the numbers look wrong: start with another ordering than Plex's
        start = next((i for i, c in enumerate(choices) if c.ordering == current),
                     next((i for i, c in enumerate(choices) if not c.own), 0))
        self.group.button(start).setChecked(True)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText(tr("Übernehmen"))
        buttons.button(QDialogButtonBox.Cancel).setText(tr("Abbrechen"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addSpacing(10)
        lay.addWidget(buttons)

    def ordering(self) -> str:
        return self.choices[self.group.checkedId()].ordering
