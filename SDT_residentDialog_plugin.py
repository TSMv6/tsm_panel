import os
from qgis.PyQt.QtWidgets import QDialog, QFileDialog, QMessageBox
from qgis.core import QgsProject
from qgis.PyQt import uic  # For loading .ui dynamically
from .tsm_settings import Config
from .step_output import StepOutput
from .sdt_runner import (run_sdt_models, default_shadow_price_file, default_checkpoint_file,
                         checkpoint_info, SDT_STAGE_TITLES)

from .SDT_resident_ui import Ui_Dialog_SDTRes


class SDTResidentModel(QDialog, Ui_Dialog_SDTRes):
    def __init__(self):
        super().__init__()

        settings = Config()
        plugin_dir = settings.get("plugin_dir")
        ui_file = os.path.join(plugin_dir, "ui/SDT_resident.ui")
        if not os.path.exists(ui_file):
            print(f"UI file not found at: {ui_file}")
            return
        uic.loadUi(ui_file, self)

        self.textBrowser.setOpenExternalLinks(True)
        self._load_help_doc(os.path.join(plugin_dir, "docs", "SDT_RESIDENT.md"))

        self.populate_layer_combobox(self.comboBox_Landuse, "Polygon")
        self.browse_SynHH.clicked.connect(lambda: self.select_file(self.lineEdit_SynHH, "open"))
        self.browse_SynPer.clicked.connect(lambda: self.select_file(self.lineEdit_SynPer, "open"))
        self.browse_Skim.clicked.connect(lambda: self.select_file(self.lineEdit_Skim, "open"))
        self.browse_ShadowPrice.clicked.connect(lambda: self.select_file(self.lineEdit_ShadowPrice, "open"))
        self.cb_generateShadowPrices.toggled.connect(self.toggle_shadow_price_file)

        self.comboBox_TeleworkShare.addItems(["7%", "10%", "15%", "20%", "25%"])
        self.comboBox_TeleworkShare.setCurrentText("15%")

        self.button_OkCancel.accepted.connect(self.update_settings)
        self.button_OkCancel.rejected.connect(self.cancel_action)
        self.Run_SDTRes.clicked.connect(lambda: self.run_SDT_resident(show_message=True))

        # Resident stages: a run starts at the chosen stage and always runs to the
        # end; earlier stages are read from the checkpoint file.
        for i, title in enumerate(SDT_STAGE_TITLES, start=1):
            self.comboBox_StartStage.addItem(f"{i} - {title}", i)
        self.comboBox_StartStage.currentIndexChanged.connect(self.toggle_stage_controls)
        self.cb_runResident.toggled.connect(self.toggle_stage_controls)
        self.browse_Checkpoint.clicked.connect(self.select_checkpoint_file)
        self.lineEdit_Checkpoint.editingFinished.connect(self.refresh_checkpoint_info)
        self.btn_RefreshCheckpoint.clicked.connect(self.refresh_checkpoint_info)

        # Prefill from Config
        if settings.get("landuse_layer"):
            name = settings.get("landuse_layer")
            if name in [self.comboBox_Landuse.itemText(i) for i in range(self.comboBox_Landuse.count())]:
                self.comboBox_Landuse.setCurrentText(name)
        if settings.get("synHH_file"):
            self.lineEdit_SynHH.setText(settings.get("synHH_file"))
        if settings.get("synPer_file"):
            self.lineEdit_SynPer.setText(settings.get("synPer_file"))
        if settings.get("skim_file"):
            self.lineEdit_Skim.setText(settings.get("skim_file"))
        if settings.get("telework_share"):
            self.comboBox_TeleworkShare.setCurrentText(settings.get("telework_share"))
        # Outputs go to <Scenario Directory>/<Output subfolder> (default SDT_Res).
        # The scenario directory itself is set only in Project Settings (never
        # written here). Visitor outputs (when Visitor is ticked) go to the
        # SDT Visitor subfolder (default SDT_Vis).
        self.out = StepOutput(self, "sdt_res", self.lineEdit_OutputSubdir, self.label_OutputPath,
                              self.browse_Outdir)
        # Shadow prices: generate (calibrate, write to the scenario folder) or
        # read a fixed file, by default from {tsm_location}/Inputs/shadowPrices.
        sp_gen = settings.get("sdt_shadow_pricing")
        self.cb_generateShadowPrices.setChecked(True if sp_gen is None else bool(sp_gen))
        self.lineEdit_ShadowPrice.setText(settings.get("sdt_shadow_price_file")
                                          or default_shadow_price_file(settings))
        self.toggle_shadow_price_file()

        # Model-selection checkboxes (Resident, Visitor), persisted in Config.
        self._cb_settings = {
            "sdt_run_resident": self.cb_runResident,
            "sdt_run_visitor":  self.cb_runVisitor,
        }
        for key, cb in self._cb_settings.items():
            v = settings.get(key)
            if v is not None:
                cb.setChecked(bool(v))

        # Stage + checkpoint file (default: <scenario>/sdt_resident_checkpoint.duckdb)
        try:
            start = int(settings.get("sdt_start_stage") or 1)
        except (TypeError, ValueError):
            start = 1
        self.comboBox_StartStage.setCurrentIndex(max(0, min(start, len(SDT_STAGE_TITLES)) - 1))
        self.lineEdit_Checkpoint.setText(self._initial_checkpoint(settings.get("sdt_checkpoint_file")))
        # A default checkpoint path follows the output subfolder; one the user
        # picked elsewhere stays put.
        self._ck_default = self._default_checkpoint()
        self.lineEdit_OutputSubdir.textChanged.connect(lambda _t: self._follow_checkpoint())
        self.toggle_stage_controls()
        self.refresh_checkpoint_info()

    def _default_checkpoint(self):
        try:
            return default_checkpoint_file(self.out.out_dir())
        except ValueError:
            return ""

    def _initial_checkpoint(self, saved):
        """Saved checkpoint path, except the old default in the scenario folder
        itself moves to the output subfolder (unless only the old file exists,
        so a resume still finds it)."""
        new = self._default_checkpoint()
        if not saved:
            return new
        scen = (Config().get("scenarioDir") or "").strip()
        legacy = default_checkpoint_file(scen)
        if scen and os.path.normcase(os.path.abspath(saved)) == os.path.normcase(os.path.abspath(legacy)):
            if os.path.isfile(new) or not os.path.isfile(legacy):
                return new
        return saved

    def _follow_checkpoint(self):
        new = self._default_checkpoint()
        if self.lineEdit_Checkpoint.text().strip() in ("", self._ck_default) and new:
            self.lineEdit_Checkpoint.setText(new)
            self.refresh_checkpoint_info()
        self._ck_default = new

    def _load_help_doc(self, md_path):
        try:
            with open(md_path, "r", encoding="utf-8") as f:
                md = f.read()
        except Exception as e:
            print(f"Could not read help doc {md_path}: {e}")
            return
        if hasattr(self.textBrowser, "setMarkdown"):
            self.textBrowser.setMarkdown(md)
        else:
            self.textBrowser.setPlainText(md)

    def toggle_shadow_price_file(self):
        """The shadow price file is an input only when prices are not generated."""
        use_file = (not self.cb_generateShadowPrices.isChecked()
                    and self.cb_generateShadowPrices.isEnabled())
        self.lineEdit_ShadowPrice.setEnabled(use_file)
        self.browse_ShadowPrice.setEnabled(use_file)

    def _start_stage(self):
        return int(self.comboBox_StartStage.currentData() or 1)

    def toggle_stage_controls(self):
        """Stages apply to a resident run. Shadow prices belong to stage 1, so
        their controls are off when the run starts at a later stage (the
        checkpoint's shadow prices and locations are reused)."""
        resident_on = self.cb_runResident.isChecked()
        self.stageGB.setEnabled(resident_on)
        stage1 = resident_on and self._start_stage() == 1
        self.cb_generateShadowPrices.setEnabled(stage1)
        self.toggle_shadow_price_file()

    def select_checkpoint_file(self):
        start_dir = os.path.dirname(self.lineEdit_Checkpoint.text()) or os.path.dirname(self._default_checkpoint())
        path, _ = QFileDialog.getSaveFileName(
            self, "Checkpoint file (saved to and read from)", start_dir,
            "DuckDB (*.duckdb);; All Files (*)",
            options=QFileDialog.Option.DontConfirmOverwrite)
        if path:
            self.lineEdit_Checkpoint.setText(path)
            self.refresh_checkpoint_info()

    def refresh_checkpoint_info(self):
        """Show which stages the checkpoint holds and when they last ran."""
        self.checkpointInfo.setPlainText(
            checkpoint_info(self.lineEdit_Checkpoint.text().strip()))

    def _model_flags(self):
        resident = self.cb_runResident.isChecked()
        visitor = self.cb_runVisitor.isChecked()
        # All resident models run; which stages actually run is set by
        # start_stage (earlier stages come from the checkpoint).
        return {
            "resident": resident,
            "wfh": resident,
            "auto_own": resident,
            "veh_type": resident,
            "mandatory": resident,
            "tour": resident,
            "stop": resident,
            "trip": resident,
            "visitor": visitor,
            "visitor_veh": visitor,
            "start_stage": self._start_stage(),
        }

    def _sync_config(self):
        """Push the dialog fields into the Config store (no UI feedback).
        False (after a warning) when the output subfolder is not valid."""
        settings = Config()
        if not self.out.commit():
            return False
        layer = self.comboBox_Landuse.currentData()
        if layer:
            settings.set("landuse_layer", layer.name())
            settings.set("landuse_layer_path", self.get_layer_path(layer))
        settings.set("synHH_file", self.lineEdit_SynHH.text())
        settings.set("synPer_file", self.lineEdit_SynPer.text())
        settings.set("skim_file", self.lineEdit_Skim.text())
        settings.set("telework_share", self.comboBox_TeleworkShare.currentText())
        settings.set("sdt_shadow_pricing", self.cb_generateShadowPrices.isChecked())
        settings.set("sdt_shadow_price_file", self.lineEdit_ShadowPrice.text().strip())
        # Persist the model-selection checkboxes and the resident stage settings.
        for key, cb in getattr(self, "_cb_settings", {}).items():
            settings.set(key, cb.isChecked())
        settings.set("sdt_start_stage", self._start_stage())
        settings.set("sdt_checkpoint_file", self.lineEdit_Checkpoint.text().strip())
        return True

    def update_settings(self):
        if not self._sync_config():
            return
        Config().check_and_save_to_file("scenario_settings_file")
        QMessageBox.information(self, "Settings Updated", "Project Specific settings have been updated.")

    def run_SDT_resident(self, show_message=False):
        if not self.comboBox_Landuse.currentData():
            QMessageBox.critical(self, "Error", "Please select a land-use layer.")
            return False
        if not self.lineEdit_SynHH.text():
            QMessageBox.critical(self, "Error", "Please select a synthetic household file.")
            return False
        if not self.lineEdit_SynPer.text():
            QMessageBox.critical(self, "Error", "Please select a synthetic person file.")
            return False
        if not self.lineEdit_Skim.text():
            QMessageBox.critical(self, "Error", "Please select a skim file.")
            return False
        if not (self.cb_runResident.isChecked() or self.cb_runVisitor.isChecked()):
            QMessageBox.critical(self, "Error", "Select at least one model to run (Resident and/or Visitor).")
            return False
        resident_start = self._start_stage() if self.cb_runResident.isChecked() else 1
        ck_file = self.lineEdit_Checkpoint.text().strip()
        if self.cb_runResident.isChecked() and not ck_file:
            QMessageBox.critical(self, "Error", "Please set a checkpoint file (stages are saved to it).")
            return False
        if resident_start > 1 and not os.path.isfile(ck_file):
            QMessageBox.critical(self, "Error",
                                 f"Starting from stage {resident_start} reuses the checkpoint, but the "
                                 f"file does not exist:\n{ck_file}\n\nStart from stage 1 to create it.")
            return False
        if resident_start == 1 and self.cb_runResident.isChecked() and \
                not self.cb_generateShadowPrices.isChecked():
            sp_file = self.lineEdit_ShadowPrice.text().strip()
            if not sp_file or not os.path.isfile(sp_file):
                QMessageBox.critical(self, "Error",
                                     "Shadow prices are not being generated, so a shadow price file is "
                                     f"required.\nFile not found: {sp_file or '(none)'}")
                return False

        if not self._sync_config():
            return False
        ok, msg = run_sdt_models(self._model_flags())
        self.refresh_checkpoint_info()
        if not ok:
            QMessageBox.critical(self, "Error", msg)
            return False
        if show_message:
            QMessageBox.information(self, "Success", msg)
        return True

    def cancel_action(self):
        self.reject()

    def select_file(self, line_edit, type):
        if type == "open":
            file_path, _ = QFileDialog.getOpenFileName(self, "Select File", "", "csv (*.csv) ;; skim (*.omx);; All Files (*)")
        else:
            file_path, _ = QFileDialog.getSaveFileName(self, "Select File", "", "csv (*.csv) ;; All Files (*)")
        if file_path:
            line_edit.setText(file_path)

    def select_directory(self, line_edit):
        directory = QFileDialog.getExistingDirectory(self, "Select Directory")
        if directory:
            line_edit.setText(directory)

    def populate_layer_combobox(self, combobox, geom_type):
        combobox.clear()
        combobox.addItem("Select a layer", None)
        for layer in [l for l in QgsProject.instance().mapLayers().values() if hasattr(l, "geometryType")]:
            if layer.geometryType() == {"Point": 0, "LineString": 1, "Polygon": 2}[geom_type]:
                combobox.addItem(layer.name(), layer)

    def get_layer_path(self, layer):
        if layer is None:
            return None
        return layer.dataProvider().dataSourceUri().split("|")[0]
