"""Output subfolder of a model-step dialog.

Every step writes its outputs to <Scenario Directory>/<Output subfolder>. The
subfolder name is edited in the step's dialog (prefilled with the default from
tsm_settings.STEP_SUBDIRS, e.g. Network, Skims, PopSyn) and created when the
step saves or runs. A blank name writes to the scenario directory itself. The scenario directory itself is set only in Project
Settings, so nothing here ever writes scenarioDir.

The dialog's .ui supplies three widgets: a QLineEdit for the subfolder name, a
Browse QPushButton and a QLabel that shows the resolved folder. Output file
fields hold FILE NAMES only. They are always written into the subfolder, and
Config keeps the full paths that downstream steps read.
"""
import os

from qgis.PyQt.QtWidgets import QFileDialog, QMessageBox

from .tsm_settings import Config, STEP_SUBDIRS, clean_subdir


def name_only(path):
    """The file name part of a path ('' for blank)."""
    return os.path.basename((path or "").strip().replace("\\", "/"))


class StepOutput:
    """Wires a dialog's output-subfolder widgets and its output file fields.

    files: (line_edit, config_key, default_name, file_filter). default_name None
    marks an optional output: blank stays blank (not written)."""

    def __init__(self, dialog, step, subdir_edit, path_label, browse_button, files=()):
        self.dlg = dialog
        self.step = step
        self.subdir_edit = subdir_edit
        self.path_label = path_label
        self.files = list(files)
        cfg = Config()
        subdir_edit.setPlaceholderText("(blank = Scenario Directory)")
        subdir_edit.setText(cfg.step_subdir(step))
        subdir_edit.setToolTip(
            "Folder inside the Scenario Directory that receives this step's outputs; "
            "created if missing (default %s). Leave blank to write to the Scenario "
            "Directory itself. The Scenario Directory is changed only in Project "
            "Settings." % STEP_SUBDIRS[step])
        browse_button.setToolTip("Pick (or create) a folder inside the Scenario Directory "
                                 "(picking the Scenario Directory itself clears the name).")
        browse_button.clicked.connect(self.select_directory)
        subdir_edit.textChanged.connect(lambda _t: self.update_label())
        for edit, key, default, _flt in self.files:
            if default:
                edit.setPlaceholderText(default)
            edit.setToolTip("File name; written to the output subfolder.")
            if cfg.get(key):
                edit.setText(name_only(cfg.get(key)))
        self.update_label()

    # -- folder ---------------------------------------------------------------
    def subdir_text(self):
        """The name on screen; '' = the scenario directory itself."""
        return self.subdir_edit.text().strip()

    def out_dir(self, create=False):
        """<Scenario Directory>/<Output subfolder>. ValueError when no scenario
        directory is set or the name is not a folder inside it."""
        if not (Config().get("scenarioDir") or "").strip():
            raise ValueError("No Scenario Directory is set. Set it in Project Settings "
                             "(Scenario Specs); this dialog only names its subfolder.")
        return Config().step_dir(self.step, self.subdir_text(), create)

    def update_label(self):
        try:
            self.path_label.setText("Writes to: " + self.out_dir())
            self.path_label.setStyleSheet("color: gray;")
        except ValueError as e:
            self.path_label.setText("Output subfolder: " + str(e))
            self.path_label.setStyleSheet("color: #b00020;")

    def select_directory(self):
        """Pick or create a folder INSIDE the scenario directory; only its
        relative name is kept."""
        scen = (Config().get("scenarioDir") or "").strip()
        if not scen:
            QMessageBox.warning(self.dlg, "Output subfolder",
                                "Set the Scenario Directory in Project Settings first.")
            return
        os.makedirs(scen, exist_ok=True)
        try:
            start = self.out_dir()
        except ValueError:
            start = scen
        directory = QFileDialog.getExistingDirectory(
            self.dlg, "Output subfolder (inside the Scenario Directory)",
            start if os.path.isdir(start) else scen)
        if not directory:
            return
        try:
            self.subdir_edit.setText(clean_subdir(directory, scen))
        except ValueError as e:
            QMessageBox.warning(self.dlg, "Output subfolder",
                                f"{e}.\n\nPick a folder inside the Scenario Directory "
                                f"({scen}); the Scenario Directory itself is changed "
                                "only in Project Settings.")

    # -- files ----------------------------------------------------------------
    def _entry(self, edit):
        return next(f for f in self.files if f[0] is edit)

    def out_file(self, edit):
        """Full path of an output file (its name inside the subfolder); '' for a
        blank optional one."""
        _e, _key, default, flt = self._entry(edit)
        name = name_only(edit.text()) or (default or "")
        if not name:
            return ""
        if not os.path.splitext(name)[1] and default:
            name += os.path.splitext(default)[1]
        return self.out_dir() + "/" + name

    def apply_defaults(self):
        """Names only in the file fields; blank required ones get their default."""
        for edit, _key, default, _flt in self.files:
            edit.setText(name_only(edit.text()) or (default or ""))
        self.update_label()

    def select_file(self, edit):
        """Choose an output file name; it is always written to the subfolder."""
        try:
            out_dir = self.out_dir()
        except ValueError as e:
            QMessageBox.warning(self.dlg, "Output subfolder", str(e))
            return
        _e, _key, default, flt = self._entry(edit)
        start = out_dir + "/" + (name_only(edit.text()) or default or "")
        path, _ = QFileDialog.getSaveFileName(
            self.dlg, "Output file name (written to the output subfolder)", start,
            flt or "All Files (*)")
        if not path:
            return
        edit.setText(name_only(path))
        if os.path.normcase(os.path.dirname(os.path.abspath(path))) != \
                os.path.normcase(os.path.abspath(out_dir)):
            QMessageBox.information(self.dlg, "Output file",
                                    f"Only the file name is used: it is written to\n{out_dir}")

    # -- save / run -----------------------------------------------------------
    def commit(self, create=True, warn=True):
        """Validate, create the folder and record the subfolder + the full file
        paths in Config. Returns the folder, or None after a warning."""
        cfg = Config()
        try:
            out_dir = self.out_dir(create=create)
        except (ValueError, OSError) as e:
            if warn:
                QMessageBox.warning(self.dlg, "Output subfolder", str(e))
            return None
        cfg.set("subdir_" + self.step, clean_subdir(self.subdir_text(), cfg.get("scenarioDir")))
        self.subdir_edit.setText(cfg.step_subdir(self.step))
        for edit, key, _default, _flt in self.files:
            cfg.set(key, self.out_file(edit))
        return out_dir
