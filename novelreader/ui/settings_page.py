"""设置页：排版、主题、书源、隐身、阅读记忆、更新检查等。"""

import os
import time
import urllib.error
import urllib.parse
import urllib.request
from PySide6.QtCore import QEvent, QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import QButtonGroup, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFontComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QMessageBox, QPushButton, QRadioButton, QSizePolicy, QSlider, QSpinBox, QVBoxLayout, QWidget
from ..config import DEFAULTS, ENCODING_CHOICES, MIN_H, MIN_W
from ..sources import BOOK_SOURCES, apply_source_config, configured_probe_keyword, configured_source_homes, enabled_sources, get_source, save_source_config_template, set_source_enabled, set_source_homes, set_source_probe_keyword, source_short_name
from ..threads import SourceDiagThread, SourceProbeAllThread, _orphan_qthread, load_source_health, save_source_health_item, summarize_diag
from .source_dialogs import SourceHomesDialog
from .widgets import _ClickLabel
from ..utils import default_font_family

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
class SettingsPage(QWidget):
    changed = Signal()
    window_size_changed = Signal(int, int)
    reload_requested = Signal()
    about_requested = Signal()
    update_requested = Signal()

    def __init__(self):
        super().__init__()
        self._loading = False
        self._probe = None
        self._probe_all = None
        self._probe_key = ""
        self._probe_elapsed = {}  # 检测全部书源：key -> 本次试搜耗时（秒）
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        form = QFormLayout()
        self.form = form
        form.setLabelAlignment(Qt.AlignRight)
        form.setSpacing(10)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)

        self.font_combo = QFontComboBox()
        self.font_combo.setMinimumWidth(120)
        self.size_spin = QSpinBox()
        self.size_spin.setRange(10, 42)
        self.line_spin = QDoubleSpinBox()
        self.line_spin.setRange(1.0, 2.6)
        self.line_spin.setSingleStep(0.1)
        self.line_spin.setDecimals(1)
        self.para_spin = QSpinBox()
        self.para_spin.setRange(0, 40)
        self.indent_spin = QSpinBox()
        self.indent_spin.setRange(0, 4)
        self.margin_spin = QSpinBox()
        self.margin_spin.setRange(0, 180)
        self.theme_combo = QComboBox()
        self.theme_combo.addItem("日间", "day")
        self.theme_combo.addItem("夜间", "night")
        self.theme_combo.addItem("护眼", "sepia")

        self.encoding_combo = QComboBox()
        for label, code in ENCODING_CHOICES:
            self.encoding_combo.addItem(label, code)
        self.encoding_combo.setToolTip(
            "自动识别失败时手动指定文字编码；修改后点“重新加载”立即生效")
        self.encoding_reload_btn = QPushButton("重新加载")
        self.encoding_reload_btn.setToolTip("按当前编码重新打开正在阅读的书")
        self.encoding_reload_btn.clicked.connect(self.reload_requested.emit)
        encoding_row = QWidget()
        encoding_lay = QHBoxLayout(encoding_row)
        encoding_lay.setContentsMargins(0, 0, 0, 0)
        encoding_lay.setSpacing(6)
        encoding_lay.addWidget(self.encoding_combo, 1)
        encoding_lay.addWidget(self.encoding_reload_btn)

        # 书源选择：单选列表（名称 + 站点地址），与阅读器的书源面板一致
        self.source_group = QGroupBox("书源")
        self.source_group.setObjectName("SourceGroup")
        sg_lay = QVBoxLayout(self.source_group)
        sg_lay.setContentsMargins(12, 8, 12, 10)
        sg_lay.setSpacing(2)

        self._source_radios = {}
        self._source_btn_group = QButtonGroup(self)
        self._source_btn_group.setExclusive(True)
        self._source_keys_by_id = {}
        self._source_health_labels = {}
        self._source_name_labels = {}
        self._source_url_labels = {}
        self._source_enable_checks = {}
        for i, (key, source) in enumerate(BOOK_SOURCES.items()):
            row = QWidget()
            row_lay = QHBoxLayout(row)
            row_lay.setContentsMargins(0, 4, 0, 4)
            row_lay.setSpacing(10)

            radio = QRadioButton()
            radio.setObjectName("SourceRadio")
            radio.toggled.connect(self._on_source_toggled)

            text_box = QVBoxLayout()
            text_box.setSpacing(1)
            name_label = _ClickLabel(source.name)
            name_label.setObjectName("SourceName")
            url_label = _ClickLabel(source.home)
            url_label.setObjectName("SourceUrl")
            name_label.clicked.connect(lambda r=radio: r.setChecked(True))
            url_label.clicked.connect(lambda r=radio: r.setChecked(True))
            text_box.addWidget(name_label)
            text_box.addWidget(url_label)

            enable_check = QCheckBox("启用")
            enable_check.setObjectName("SourceEnable")
            enable_check.setToolTip(
                "勾上才参与聚合搜索/批量检测；取消勾选等于在 sources.json 里写 "
                "enabled: false（立即生效，不用重启）")
            enable_check.setChecked(bool(getattr(source, "enabled", True)))
            enable_check.toggled.connect(
                lambda checked, k=key: self._on_source_enable_toggled(k, checked))

            health = QLabel("")
            health.setObjectName("SourceHealth")
            health.setToolTip("还没检测过；点下方“检测全部书源”")
            row_lay.addWidget(radio, 0, Qt.AlignTop)
            row_lay.addLayout(text_box, 1)
            row_lay.addWidget(enable_check, 0, Qt.AlignTop)
            row_lay.addWidget(health, 0, Qt.AlignTop)
            sg_lay.addWidget(row)
            self._source_radios[key] = radio
            self._source_keys_by_id[i] = key
            self._source_health_labels[key] = health
            self._source_name_labels[key] = name_label
            self._source_url_labels[key] = url_label
            self._source_enable_checks[key] = enable_check
            self._source_btn_group.addButton(radio, i)

        self._source_note = QLabel("")
        self._source_note.setObjectName("SourceNote")
        self._source_note.setWordWrap(True)
        sg_lay.addWidget(self._source_note)

        test_row = QHBoxLayout()
        test_row.setSpacing(6)
        self.test_btn = QPushButton("诊断当前书源")
        self.test_btn.setToolTip(
            "对当前选中的书源走一遍诊断：首页 → 搜索 → 目录 → 正文（整本文件型书源到书籍页）；\n"
            "失败时会把当时抓到的页面存到 logs/source_diag_*.html，方便排查站点改版")
        self.test_btn.clicked.connect(self.test_source)
        self.test_all_btn = QPushButton("检测全部书源")
        self.test_all_btn.setToolTip(
            "逐个试搜一次，结果会记在左侧状态列里：✔ 搜到结果可用；⚠ 仅能连通（没搜到结果，"
            "没验证目录/正文）；✘ 不可用")
        self.test_all_btn.clicked.connect(self.test_all_sources)
        self.source_home_btn = QPushButton("编辑书源…")
        self.source_home_btn.setToolTip(
            "给当前选中的书源增删候选域名、调整主域名/镜像顺序，并可改「检测关键词」"
            "（保存后立即生效）")
        self.source_home_btn.clicked.connect(self.edit_source_homes)
        self.source_cfg_btn = QPushButton("书源配置")
        self.source_cfg_btn.setToolTip(
            "打开 sources.json：可手动改域名、限速（concurrency / request_interval）、"
            "检测关键词（probe_keyword）等；改完点「重新加载配置」不必重启")
        self.source_cfg_btn.clicked.connect(self.open_source_config)
        self.source_reload_btn = QPushButton("重新加载配置")
        self.source_reload_btn.setToolTip(
            "手工改过 sources.json 之后点这里重新读入（启停、域名、限速、检测关键词立即生效，"
            "不用重启阅读器）")
        self.source_reload_btn.clicked.connect(self.reload_source_config)
        self.source_disable_btn = QPushButton("停用不可用的")
        self.source_disable_btn.setToolTip(
            "按上次检测结果，一键停用所有「✘ 不可用」的书源（不参与聚合搜索/检测，可随时勾回来）")
        self.source_disable_btn.clicked.connect(self.disable_unhealthy_sources)
        test_row.addWidget(self.test_btn)
        test_row.addWidget(self.test_all_btn)
        test_row.addWidget(self.source_home_btn)
        sg_lay.addLayout(test_row)

        cfg_row = QHBoxLayout()
        cfg_row.setSpacing(6)
        cfg_row.addWidget(self.source_cfg_btn)
        cfg_row.addWidget(self.source_reload_btn)
        cfg_row.addWidget(self.source_disable_btn)
        cfg_row.addStretch(1)
        sg_lay.addLayout(cfg_row)
        self.test_label = QLabel("")
        self.test_label.setObjectName("SourceNote")
        self.test_label.setWordWrap(True)
        sg_lay.addWidget(self.test_label)
        self.refresh_source_health()

        form.addRow("字体", self.font_combo)
        form.addRow("字号", self.size_spin)
        form.addRow("行距", self.line_spin)
        form.addRow("段距", self.para_spin)
        form.addRow("首行缩进（字）", self.indent_spin)
        form.addRow("页边距", self.margin_spin)
        form.addRow("主题", self.theme_combo)
        form.addRow("文字编码", encoding_row)

        self.brightness_slider = QSlider(Qt.Horizontal)
        self.brightness_slider.setRange(0, 100)
        self.brightness_slider.setSingleStep(5)
        self.brightness_slider.setPageStep(10)
        self.brightness_label = QLabel("50%")
        self.brightness_label.setMinimumWidth(40)
        self.brightness_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.brightness_slider.valueChanged.connect(
            lambda v: self.brightness_label.setText("%d%%" % v))

        bright_row = QWidget()
        bright_lay = QHBoxLayout(bright_row)
        bright_lay.setContentsMargins(0, 0, 0, 0)
        bright_lay.setSpacing(6)
        bright_lay.addWidget(self.brightness_slider, 1)
        bright_lay.addWidget(self.brightness_label)
        form.addRow("字体亮度", bright_row)

        self.purity_slider = QSlider(Qt.Horizontal)
        self.purity_slider.setRange(0, 100)
        self.purity_slider.setSingleStep(5)
        self.purity_slider.setPageStep(10)
        self.purity_slider.setToolTip(
            "背景颜色纯度：越高背景色越浓（暗色更接近纯黑，浅色更接近纯白）")
        self.purity_label = QLabel("0%")
        self.purity_label.setMinimumWidth(40)
        self.purity_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.purity_slider.valueChanged.connect(
            lambda v: self.purity_label.setText("%d%%" % v))

        purity_row = QWidget()
        purity_lay = QHBoxLayout(purity_row)
        purity_lay.setContentsMargins(0, 0, 0, 0)
        purity_lay.setSpacing(6)
        purity_lay.addWidget(self.purity_slider, 1)
        purity_lay.addWidget(self.purity_label)
        form.addRow("背景纯度", purity_row)

        self.win_w_spin = QSpinBox()
        self.win_w_spin.setRange(MIN_W, 2560)
        self.win_w_spin.setSingleStep(10)
        self.win_w_spin.setSuffix(" px")
        self.win_h_spin = QSpinBox()
        self.win_h_spin.setRange(MIN_H, 1600)
        self.win_h_spin.setSingleStep(10)
        self.win_h_spin.setSuffix(" px")
        self.win_apply_btn = QPushButton("应用")
        self.win_apply_btn.clicked.connect(self._apply_window_size)

        self.panel_slider = QSlider(Qt.Horizontal)
        self.panel_slider.setRange(0, 620)
        self.panel_slider.setSingleStep(10)
        self.panel_slider.setPageStep(40)
        self.panel_slider.setToolTip(
            "0 = 随窗口自适应；向右拖动可固定侧栏宽度（280–620 px）")
        self.panel_label = QLabel("自动")
        self.panel_label.setMinimumWidth(48)
        self.panel_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.panel_auto_btn = QPushButton("自适应")
        self.panel_auto_btn.setToolTip("侧栏宽度随窗口宽度自动变化")
        self.panel_auto_btn.clicked.connect(lambda: self.panel_slider.setValue(0))
        self.panel_slider.valueChanged.connect(self._update_panel_label)

        panel_row = QWidget()
        panel_lay = QHBoxLayout(panel_row)
        panel_lay.setContentsMargins(0, 0, 0, 0)
        panel_lay.setSpacing(6)
        panel_lay.addWidget(self.panel_slider, 1)
        panel_lay.addWidget(self.panel_label)
        panel_lay.addWidget(self.panel_auto_btn)
        form.addRow("侧栏宽度", panel_row)

        win_row = QWidget()
        win_lay = QHBoxLayout(win_row)
        win_lay.setContentsMargins(0, 0, 0, 0)
        win_lay.setSpacing(4)
        win_lay.addWidget(self.win_w_spin, 1)
        win_lay.addWidget(QLabel("×"))
        win_lay.addWidget(self.win_h_spin, 1)
        win_lay.addWidget(self.win_apply_btn)
        form.addRow("窗口大小", win_row)

        self.stealth_check = QCheckBox("鼠标移出窗口后自动隐身")
        self.stealth_check.setToolTip(
            "开启后，鼠标一旦移出窗口（含侧栏、弹出菜单和对话框）就会自动隐藏：\n"
            "屏幕、任务栏和 Alt+Tab 中都找不到；鼠标移回原窗口区域即自动恢复显示。\n"
            "也可按全局热键 Ctrl+Shift+H 或再次运行程序唤回。\n"
            "需要已注册全局热键（keyboard 库）才能开启。")
        form.addRow("隐身模式", self.stealth_check)

        self.remember_check = QCheckBox("重新打开时自动打开上次读的书")
        self.remember_check.setToolTip(
            "开启后，下次启动会自动打开上次阅读的书，并回到上次读到位置；\n"
            "关闭则启动后停在欢迎页（阅读进度仍然会保存）。")
        form.addRow("阅读记忆", self.remember_check)

        self.insecure_ssl_check = QCheckBox("忽略 HTTPS 证书错误")
        self.insecure_ssl_check.setToolTip(
            "默认会校验 HTTPS 证书；只有个别书源证书异常、确认可信时再开启（不推荐）。\n"
            "开启后所有抓取和下载都不校验证书，可能被中间人篡改内容。")
        form.addRow("网络证书", self.insecure_ssl_check)

        self.update_check = QCheckBox("启动时自动检查更新")
        self.update_check.setToolTip(
            "开启后每天最多一次在后台查询 GitHub 上的最新版本，有新版本时可一键下载并替换；\n"
            "也可以在下方点“检查更新”手动检查。")
        form.addRow("版本更新", self.update_check)

        self.auto_check_sources_check = QCheckBox("书源超过 7 天没检测时自动巡检")
        self.auto_check_sources_check.setToolTip(
            "开启后，若书源健康记录缺失或超过 7 天，启动后会在后台静默各搜一次；\n"
            "有书源不可用时用一条提示告诉你，详情在书源列表里看。")
        form.addRow("书源巡检", self.auto_check_sources_check)

        lay.addLayout(form)
        lay.addWidget(self.source_group)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        self.reset_btn = QPushButton("恢复默认")
        self.reset_btn.clicked.connect(self.reset)
        self.update_btn = QPushButton("检查更新")
        self.update_btn.setToolTip("立即查询 GitHub 上的最新版本")
        self.update_btn.clicked.connect(self.update_requested.emit)
        self.about_btn = QPushButton("关于 / 版本")
        self.about_btn.clicked.connect(self.about_requested.emit)
        btn_row.addWidget(self.reset_btn)
        btn_row.addWidget(self.update_btn)
        btn_row.addWidget(self.about_btn)
        btn_row.addStretch(1)
        lay.addLayout(btn_row)
        lay.addStretch(1)

        self.font_combo.currentFontChanged.connect(self._on_change)
        self.size_spin.valueChanged.connect(self._on_change)
        self.line_spin.valueChanged.connect(self._on_change)
        self.para_spin.valueChanged.connect(self._on_change)
        self.indent_spin.valueChanged.connect(self._on_change)
        self.margin_spin.valueChanged.connect(self._on_change)
        self.theme_combo.currentIndexChanged.connect(self._on_change)
        self.encoding_combo.currentIndexChanged.connect(self._on_change)
        self.brightness_slider.valueChanged.connect(self._on_change)
        self.purity_slider.valueChanged.connect(self._on_change)
        self.panel_slider.valueChanged.connect(self._on_change)
        self.stealth_check.toggled.connect(self._on_change)
        self.remember_check.toggled.connect(self._on_change)
        self.insecure_ssl_check.toggled.connect(self._on_change)
        self.update_check.toggled.connect(self._on_change)
        self.auto_check_sources_check.toggled.connect(self._on_change)

    def _update_panel_label(self, v):
        if 0 < v < 280:
            v = 280
            self.panel_slider.blockSignals(True)
            self.panel_slider.setValue(v)
            self.panel_slider.blockSignals(False)
        if v <= 0:
            self.panel_label.setText("自动")
        else:
            self.panel_label.setText("%d px" % v)

    def current_source_key(self):
        idx = self._source_btn_group.checkedId()
        return self._source_keys_by_id.get(idx, "bqg9")

    def _on_source_toggled(self, checked):
        if not checked:
            return
        if not self._loading and self._probe is not None:
            self.stop_probe()
        source = get_source(self.current_source_key())
        self._source_note.setText(getattr(source, "note", ""))
        self.test_label.setText("")
        if not self._loading:
            self.changed.emit()

    def _on_source_enable_toggled(self, key, checked):
        """勾选框直接写 sources.json 并立即生效（停用的书源不参与聚合搜索/检测）。"""
        if self._loading:
            return
        ok = set_source_enabled(key, bool(checked))
        check = self._source_enable_checks.get(key)
        if not ok:
            if check is not None:
                check.blockSignals(True)
                check.setChecked(not checked)
                check.blockSignals(False)
            self.test_label.setStyleSheet("color:#e5534b;")
            self.test_label.setText("保存书源启停失败：sources.json 写不进去")
            return
        self.test_label.setStyleSheet("")
        self.test_label.setText("%s 已%s（立即生效）"
                                % (source_short_name(get_source(key)),
                                   "启用" if checked else "停用"))
        self.refresh_source_health()
        self._apply_source_row_compact()

    def edit_source_homes(self):
        """弹窗改当前书源的候选域名（主域名 + 镜像）与检测关键词，保存后立即生效。"""
        key = self.current_source_key()
        src = get_source(key)
        homes = configured_source_homes(key) or [getattr(src, "home", "")]
        dlg = SourceHomesDialog(source_short_name(src), homes, self,
                                probe_keyword=configured_probe_keyword(key))
        if dlg.exec() != QDialog.Accepted:
            return
        if not set_source_homes(key, dlg.homes()):
            QMessageBox.warning(self, "编辑书源",
                                "保存书源域名失败，请检查 sources.json 是否可写。")
            return
        if not set_source_probe_keyword(key, dlg.probe_keyword()):
            QMessageBox.warning(self, "编辑书源",
                                "保存检测关键词失败，请检查 sources.json 是否可写。")
            return
        self._apply_source_row_compact()
        self.refresh_source_health()
        self._source_note.setText(getattr(src, "note", ""))
        self.test_label.setStyleSheet("")
        self.test_label.setText("%s 已更新（立即生效）：%s · 检测关键词：%s"
                                % (source_short_name(src),
                                   "、".join(configured_source_homes(key)),
                                   getattr(src, "probe_keyword", "") or "-"))

    def _sync_source_enable_checks(self):
        """把勾选框同步成书源实例上的 enabled（外部改过 sources.json 之后用）。"""
        for key, check in self._source_enable_checks.items():
            want = bool(getattr(BOOK_SOURCES.get(key), "enabled", True))
            if check.isChecked() == want:
                continue
            check.blockSignals(True)
            check.setChecked(want)
            check.blockSignals(False)

    def reload_source_config(self):
        """重新读入 sources.json：手工改过配置后不必重启阅读器。"""
        try:
            apply_source_config()
        except Exception as e:
            self.test_label.setStyleSheet("color:#e5534b;")
            self.test_label.setText("重新加载书源配置失败：%s" % str(e)[:120])
            return
        self._sync_source_enable_checks()
        self._apply_source_row_compact()
        self.refresh_source_health()
        self._source_note.setText(getattr(get_source(self.current_source_key()), "note", ""))
        self.test_label.setStyleSheet("")
        self.test_label.setText("书源配置已重新加载（%s）：%d 个启用 / %d 个停用"
                                % (time.strftime("%H:%M:%S"),
                                   len(enabled_sources()),
                                   len(BOOK_SOURCES) - len(enabled_sources())))

    def disable_unhealthy_sources(self):
        """按上次检测结果一键停用所有不可用的书源（可随时在勾选框里勾回来）。"""
        data = load_source_health()
        keys = [key for key in BOOK_SOURCES
                if getattr(BOOK_SOURCES.get(key), "enabled", True)
                and isinstance(data.get(key), dict) and data[key].get("ok") is False]
        if not keys:
            QMessageBox.information(
                self, "停用不可用书源",
                "没有检测为不可用的书源。\n（先在“检测全部书源”里跑一轮，结果才会记录在这里）")
            return
        names = "、".join(source_short_name(BOOK_SOURCES[key]) for key in keys)
        if QMessageBox.question(
                self, "停用不可用书源",
                "将停用以下 %d 个上次检测不可用的书源：\n%s\n\n"
                "停用后它们不参与聚合搜索/批量检测，随时可以在勾选框里重新启用。"
                % (len(keys), names),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        failed = [key for key in keys if not set_source_enabled(key, False)]
        self._sync_source_enable_checks()
        self.refresh_source_health()
        self._apply_source_row_compact()
        if failed:
            self.test_label.setStyleSheet("color:#e5534b;")
            self.test_label.setText("停用失败（sources.json 写不进去）：%s"
                                    % "、".join(source_short_name(BOOK_SOURCES[k])
                                               for k in failed))
            return
        self.test_label.setStyleSheet("")
        self.test_label.setText("已停用 %d 个不可用的书源：%s"
                                % (len(keys), names))

    def test_source(self):
        if self._probe is not None and self._probe.isRunning():
            return
        if self._probe_all is not None and self._probe_all.isRunning():
            return
        self._probe_key = self.current_source_key()
        self.test_btn.setEnabled(False)
        self.test_label.setText(
            "诊断中（首页 → 搜索 → 目录 → 正文；整本型书源验证到书籍页，约十几秒）…")
        self.test_label.setStyleSheet("")
        self._probe = SourceDiagThread(get_source(self._probe_key), self)
        self._probe.done.connect(self._on_diag_done)
        self._probe.start()

    def _on_diag_done(self, ok, steps, dump):
        self.test_btn.setEnabled(True)
        lines = []
        for s in (steps or []):
            lines.append("%s %s %s" % (s.get("step", ""),
                                       "✔" if s.get("ok") else "✘",
                                       s.get("msg", "")))
        if dump:
            lines.append("失败时的页面已保存：%s" % dump)
        self.test_label.setText("\n".join(lines) or "没有结果")
        self.test_label.setStyleSheet("" if ok else "color:#e5534b;")
        elapsed = getattr(self._probe, "search_elapsed", None)
        save_source_health_item(self._probe_key, ok, summarize_diag(steps, dump),
                                elapsed=elapsed)
        self.refresh_source_health()
        self._probe = None

    def open_source_config(self):
        """打开 sources.json（首次会自动生成内置模板）供用户改域名/镜像域名。"""
        path = save_source_config_template()
        if not os.path.isfile(path):
            QMessageBox.warning(self, "书源配置", "无法创建配置文件：\n%s" % path)
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def test_all_sources(self):
        if self._probe_all is not None and self._probe_all.isRunning():
            return
        if self._probe is not None and self._probe.isRunning():
            return
        self.test_btn.setEnabled(False)
        self.test_all_btn.setEnabled(False)
        self.test_label.setStyleSheet("")
        self.test_label.setText("正在检测全部书源（0/%d）…" % len(enabled_sources()))
        thread = SourceProbeAllThread(self)
        thread.progress.connect(self._on_probe_all_progress)
        thread.timing.connect(self._on_probe_all_timing)
        thread.one.connect(self._on_probe_all_one)
        thread.done.connect(self._on_probe_all_done)
        self._probe_all = thread
        thread.start()

    def _on_probe_all_progress(self, key, done, total):
        src = get_source(key)
        self.test_label.setText("正在检测 %s（%d/%d）…"
                                % (src.name, done + 1, total))

    def _on_probe_all_timing(self, key, elapsed):
        """记下这个书源本次试搜花了多久（紧接着的 one 回调会把它写进健康记录）。"""
        self._probe_elapsed[key] = float(elapsed or 0.0)

    def _on_probe_all_one(self, key, ok, message, verified=True):
        save_source_health_item(key, ok, message, verified=verified,
                                elapsed=self._probe_elapsed.pop(key, None))
        self.refresh_source_health()
        self._apply_source_row_compact()  # 镜像域名可能已切换，刷新显示地址

    def _on_probe_all_done(self):
        self.test_btn.setEnabled(True)
        self.test_all_btn.setEnabled(True)
        self._probe_all = None
        data = load_source_health()
        keys = [k for k in BOOK_SOURCES if getattr(get_source(k), "enabled", True)]
        ok_n = sum(1 for k in keys
                   if isinstance(data.get(k), dict) and data[k].get("ok")
                   and data[k].get("verified", True) is not False)
        partial_n = sum(1 for k in keys
                        if isinstance(data.get(k), dict) and data[k].get("ok")
                        and data[k].get("verified", True) is False)
        text = ("检测完成：%d/%d 个书源可用（鼠标停在右侧状态上看详情）"
                % (ok_n, len(keys)))
        if partial_n:
            text = text[:-1] + "，%d 个仅能连通未验证）" % partial_n
        self.test_label.setText(text)

    def refresh_source_health(self):
        data = load_source_health()
        for key, label in self._source_health_labels.items():
            if not getattr(BOOK_SOURCES.get(key), "enabled", True):
                label.setText("已停用")
                label.setStyleSheet("color:#999999; font-size:11px;")
                label.setToolTip("已在 sources.json 里设为 enabled: false")
                continue
            item = data.get(key)
            if not isinstance(item, dict):
                label.setText("")
                label.setToolTip("还没检测过；点下方“检测全部书源”")
                label.setStyleSheet("")
                continue
            ok = bool(item.get("ok"))
            verified = item.get("verified", True) is not False
            narrow = bool(getattr(self, "_narrow_form", False))
            if ok and verified:
                text = "✔" if narrow else "✔ 可用"
                label.setStyleSheet("color:#2da44e; font-size:11px;")
            elif ok:
                text = "⚠" if narrow else "⚠ 仅连通"
                label.setStyleSheet("color:#d29922; font-size:11px;")
            else:
                text = "✘" if narrow else "✘ 不可用"
                label.setStyleSheet("color:#e5534b; font-size:11px;")
            elapsed = self._health_elapsed(item)
            if elapsed and not narrow:
                text += " %.1fs" % elapsed
            label.setText(text)
            try:
                ts = time.strftime("%m-%d %H:%M",
                                   time.localtime(int(item.get("time", 0))))
            except Exception:
                ts = ""
            tip = "%s 检测：%s" % (ts, item.get("msg", ""))
            if elapsed:
                tip += "\n本次试搜耗时 %.2f 秒" % elapsed
            try:
                fails = int(item.get("fails", 0) or 0)
            except Exception:
                fails = 0
            if fails > 0 and not ok:
                tip += "\n连续失败 %d 次" % fails
            if ok and not verified:
                tip += "\n（仅能连通，没验证到目录/正文，不代表完整可用）"
            label.setToolTip(tip)

    @staticmethod
    def _health_elapsed(item):
        """健康记录里的试搜耗时（秒）；没记录过返回 0。"""
        try:
            return float(item.get("elapsed", 0) or 0)
        except Exception:
            return 0.0

    def stop_probe(self):
        """设置页被关闭/程序退出时收尾探测线程，避免销毁运行中的 QThread。"""
        for attr in ("_probe", "_probe_all"):
            t = getattr(self, attr, None)
            setattr(self, attr, None)
            if t is None:
                continue
            try:
                t.cancel()
            except Exception:
                pass
            _orphan_qthread(t, 1200)
        self.test_btn.setEnabled(True)
        self.test_all_btn.setEnabled(True)

    def _apply_window_size(self):
        self.window_size_changed.emit(self.win_w_spin.value(), self.win_h_spin.value())

    def set_window_size(self, w, h):
        self.win_w_spin.blockSignals(True)
        self.win_h_spin.blockSignals(True)
        self.win_w_spin.setValue(max(MIN_W, min(2560, w)))
        self.win_h_spin.setValue(max(MIN_H, min(1600, h)))
        self.win_w_spin.blockSignals(False)
        self.win_h_spin.blockSignals(False)

    def _on_change(self, *args):
        if not self._loading:
            self.changed.emit()

    def values(self):
        return {
            "font_family": self.font_combo.currentFont().family(),
            "font_size": self.size_spin.value(),
            "line_height": round(self.line_spin.value(), 2),
            "para_spacing": self.para_spin.value(),
            "indent": self.indent_spin.value(),
            "margin": self.margin_spin.value(),
            "theme": self.theme_combo.currentData(),
            "text_brightness": self.brightness_slider.value(),
            "bg_purity": self.purity_slider.value(),
            "panel_width": self.panel_slider.value(),
            "book_source": self.current_source_key(),
            "file_encoding": self.encoding_combo.currentData(),
            "stealth_hide": bool(self.stealth_check.isChecked()),
            "insecure_ssl": bool(self.insecure_ssl_check.isChecked()),
            "remember_last_book": bool(self.remember_check.isChecked()),
            "check_update": bool(self.update_check.isChecked()),
            "auto_check_sources": bool(self.auto_check_sources_check.isChecked()),
        }

    def set_values(self, cfg):
        self._loading = True
        self.font_combo.setCurrentFont(QFont(cfg.get("font_family") or default_font_family()))
        self.size_spin.setValue(int(cfg["font_size"]))
        self.line_spin.setValue(float(cfg["line_height"]))
        self.para_spin.setValue(int(cfg["para_spacing"]))
        self.indent_spin.setValue(int(cfg["indent"]))
        self.margin_spin.setValue(int(cfg["margin"]))
        idx = self.theme_combo.findData(cfg["theme"])
        if idx >= 0:
            self.theme_combo.setCurrentIndex(idx)

        enc_idx = self.encoding_combo.findData(cfg.get("file_encoding", ""))
        self.encoding_combo.setCurrentIndex(enc_idx if enc_idx >= 0 else 0)

        key = cfg.get("book_source", "bqg9")
        if key not in self._source_radios:
            key = "bqg9"
        self._source_radios[key].setChecked(True)
        self._on_source_toggled(True)

        b = int(cfg.get("text_brightness", 50))
        b = max(0, min(100, b))
        self.brightness_slider.setValue(b)
        self.brightness_label.setText("%d%%" % b)

        p = int(cfg.get("bg_purity", 0))
        p = max(0, min(100, p))
        self.purity_slider.setValue(p)
        self.purity_label.setText("%d%%" % p)

        pw = int(cfg.get("panel_width", 0))
        pw = max(0, min(620, pw))
        self.panel_slider.setValue(pw)
        self._update_panel_label(pw)
        self.stealth_check.setChecked(bool(cfg.get("stealth_hide", False)))
        self.insecure_ssl_check.setChecked(bool(cfg.get("insecure_ssl", False)))
        self.remember_check.setChecked(bool(cfg.get("remember_last_book", True)))
        self.update_check.setChecked(bool(cfg.get("check_update", True)))
        self.auto_check_sources_check.setChecked(
            bool(cfg.get("auto_check_sources", True)))
        self._loading = False

    def reset(self):
        self.set_values(DEFAULTS)
        self.changed.emit()

    def _available_width(self):
        """侧栏可用宽度：滚动区 viewport 的宽度（自身宽度受最小尺寸提示撑大）。"""
        parent = self.parentWidget()
        try:
            if parent is not None:
                return parent.width()
        except Exception:
            pass
        return self.width()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._apply_responsive_form()

    def showEvent(self, e):
        super().showEvent(e)
        parent = self.parentWidget()
        if parent is not None and not getattr(self, "_filter_installed", False):
            parent.installEventFilter(self)
            self._filter_installed = True
        self._apply_responsive_form()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize:
            self._apply_responsive_form()
        return super().eventFilter(obj, event)

    def _apply_responsive_form(self):
        """侧栏较窄时把“标签+控件”改为上下排，避免整列被裁掉。"""
        narrow = self._available_width() < 340
        if getattr(self, "_narrow_form", None) == narrow:
            return
        self._narrow_form = narrow
        if narrow:
            self.form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
            self.form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            self.form.setSpacing(4)
            self.form.setVerticalSpacing(6)
        else:
            self.form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.DontWrapRows)
            self.form.setLabelAlignment(Qt.AlignRight)
            self.form.setSpacing(10)
        # 窗口大小行的两个 SpinBox 允许收缩（否则一行最少要 350px）
        for w in (self.win_w_spin, self.win_h_spin):
            w.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        # 书源操作按钮在窄侧栏里换成短文字并允许收缩，避免撑出横向滚动条
        self.test_btn.setText("测当前" if narrow else "测试当前书源")
        self.test_all_btn.setText("测全部" if narrow else "检测全部书源")
        self.source_home_btn.setText("书源" if narrow else "编辑书源…")
        self.source_cfg_btn.setText("配置" if narrow else "书源配置")
        self.source_reload_btn.setText("重载" if narrow else "重新加载配置")
        self.source_disable_btn.setText("停用" if narrow else "停用不可用的")
        self.about_btn.setText("关于" if narrow else "关于 / 版本")
        for btn in (self.test_btn, self.test_all_btn, self.source_home_btn,
                    self.source_cfg_btn, self.source_reload_btn,
                    self.source_disable_btn, self.reset_btn, self.update_btn,
                    self.about_btn):
            if narrow:
                btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                btn.setMinimumWidth(52)
            else:
                btn.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
                btn.setMinimumWidth(0)
        # 书源行只显示名称+域名（完整地址放在悬停提示里），避免被长网址撑宽
        self._apply_source_row_compact()
        self.refresh_source_health()
        self.updateGeometry()

    def _apply_source_row_compact(self):
        """书源行名称去掉“（内置）”、网址只留域名并截短（完整地址放悬停提示）。"""
        for key, label in self._source_name_labels.items():
            src = BOOK_SOURCES.get(key)
            if src is not None:
                label.setText(src.name.replace("（内置）", ""))
        for key, label in self._source_url_labels.items():
            src = BOOK_SOURCES.get(key)
            if src is None:
                continue
            full = getattr(src, "home", "")
            host = urllib.parse.urlsplit(full).netloc or full
            fm = label.fontMetrics()
            try:
                short = fm.elidedText(host, Qt.ElideMiddle, 118)
            except Exception:
                short = host[:20]
            label.setText(short)
            label.setToolTip(full)
