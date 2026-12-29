"""网络搜书对话框（搜索、聚合、下载队列、断点恢复）。"""

import json
import os
import re
import time
from PySide6.QtCore import QEvent, QTimer, QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QAbstractItemView, QComboBox, QDialog, QGroupBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMessageBox, QProgressBar, QPushButton, QSizePolicy, QSpinBox, QTabWidget, QVBoxLayout, QWidget
from ..paths import default_shelf_dir
from ..settings import SETTINGS
from ..sources import BOOK_SOURCES, enabled_sources, get_source, source_short_name
from ..threads import AGGREGATE_KEY, BookInfoEnrichThread, DownloadThread, FileDownloadThread, MissingFixThread, SearchAllThread, SearchThread, TocRefreshThread, _orphan_qthread, _orphan_threads, load_source_health, remove_incomplete_download, scan_incomplete_downloads, source_key_for_url
from ..utils import safe_filename

SEARCH_HISTORY_KEY = "search/history"  # settings.json：最近搜索过的关键词（JSON 数组）
SEARCH_HISTORY_MAX = 20


def load_search_history():
    """读取搜索历史（最近在前，去重，最多 SEARCH_HISTORY_MAX 条）。"""
    try:
        raw = SETTINGS.value(SEARCH_HISTORY_KEY, "", type=str)
        data = json.loads(raw) if raw else []
    except Exception:
        data = []
    out = []
    for item in data if isinstance(data, list) else []:
        text = str(item or "").strip()
        if text and text not in out:
            out.append(text)
    return out[:SEARCH_HISTORY_MAX]


def remember_search(keyword):
    """记下这次的关键词（放到最前、去重、最多 20 条），返回更新后的历史。"""
    text = str(keyword or "").strip()
    items = load_search_history()
    if not text:
        return items
    items = ([text] + [k for k in items if k != text])[:SEARCH_HISTORY_MAX]
    try:
        SETTINGS.setValue(SEARCH_HISTORY_KEY, json.dumps(items, ensure_ascii=False))
    except Exception:
        pass
    return items


def clear_search_history():
    try:
        SETTINGS.remove(SEARCH_HISTORY_KEY)
    except Exception:
        pass

# ---- 以下代码从原单文件 online_reader.pyw 按功能拆分而来 ----
class OnlineSearchDialog(QDialog):
    """网络搜书：选书源 → 搜索（可翻页）→ 下载整本并入库到书架文件夹。"""

    def __init__(self, parent, source_key):
        super().__init__(parent)
        self.setObjectName("NetSearchDialog")
        self.setWindowTitle("网络搜书")
        self.setMinimumSize(680, 590)
        # 标题栏也给出原生最小化按钮
        self.setWindowFlag(Qt.WindowMinimizeButtonHint, True)

        self.page = 1
        self.total_pages = 1
        self.hits = []
        self.search_thread = None
        self.search_all_thread = None
        self._agg_results = {}  # key -> (ok, SearchPage|None, msg, elapsed)
        self.download_thread = None
        self._missing_thread = None
        self._toc_thread = None
        self._toc_row = -1
        self._download_path = ""
        self._pending_notices = []
        self._direct_mode = False
        self._owner_window = None
        self.enrich_threads = []
        self._enrich_seq = 0
        self._search_started = 0.0
        self._search_wait_msg = ""  # 限流等待提示（“站点限流，约 8 秒后重试…”）
        self._agg_wait = {}  # key -> 聚合搜索时该源正在等待的提示
        self.download_queue = []
        self.active_job = None
        self.failed_jobs = []
        self.incomplete_items = []
        self._incomplete_active = set()
        self.shelf_rescan_timer = QTimer(self)
        self.shelf_rescan_timer.setSingleShot(True)
        self.shelf_rescan_timer.setInterval(900)
        self.shelf_rescan_timer.timeout.connect(self._rescan_shelf)
        self.search_timer = QTimer(self)
        self.search_timer.setInterval(1000)
        self.search_timer.timeout.connect(self._tick_search)

        lay = QVBoxLayout(self)
        lay.setSpacing(8)

        # 书源 + 关键词
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(QLabel("书源"))
        self.source_combo = QComboBox()
        self.source_combo.addItem("全部书源（聚合）", AGGREGATE_KEY)
        self.source_combo.setItemData(
            0, "同时搜索所有可用书源，结果按书名+作者合并去重", Qt.ToolTipRole)
        self.source_combo.setToolTip("可选“全部书源（聚合）”一次搜完所有站点")
        health = load_source_health()
        for key, source in BOOK_SOURCES.items():
            if not getattr(source, "enabled", True):
                continue
            label = source.name
            item = health.get(key)
            if isinstance(item, dict) and item.get("ok") is False:
                label += "（上次检测不可用）"  # 仍可点，站点可能已恢复
            elif isinstance(item, dict) and item.get("verified") is False:
                label += "（上次仅能连通）"
            self.source_combo.addItem(label, key)
        idx = self.source_combo.findData(source_key)
        if idx < 0:
            idx = 0
        self.source_combo.setCurrentIndex(idx)
        self.source_combo.setMinimumWidth(150)
        row.addWidget(self.source_combo)

        # 可编辑下拉框：输入框 + 最近搜索历史（最多 20 条，保存在 settings 里）
        self.keyword_combo = QComboBox()
        self.keyword_combo.setEditable(True)
        self.keyword_combo.setInsertPolicy(QComboBox.NoInsert)
        self.keyword_combo.setToolTip("输入书名或作者，回车搜索；下拉可选最近搜索过的关键词")
        self.keyword_combo.lineEdit().setPlaceholderText("输入书名或作者，回车搜索")
        self.edit = self.keyword_combo.lineEdit()  # 别名：沿用按输入框操作的代码
        row.addWidget(self.keyword_combo, 1)

        self.search_btn = QPushButton("搜索")
        row.addWidget(self.search_btn)

        self.history_btn = QPushButton("清空历史")
        self.history_btn.setToolTip("清空搜索历史（最近 20 条记录保存在设置里）")
        self.history_btn.clicked.connect(self._clear_search_history)
        row.addWidget(self.history_btn)
        lay.addLayout(row)
        self._refresh_history_combo()

        # 翻页
        page_row = QHBoxLayout()
        page_row.setSpacing(6)
        self.prev_btn = QPushButton("上一页")
        self.next_btn = QPushButton("下一页")
        self.page_label = QLabel("第 1 / 1 页")
        self.page_label.setObjectName("NetPageLabel")
        self.status_label = QLabel("")
        self.status_label.setObjectName("NetStatus")
        # 状态文字可能很长（聚合搜索的书源明细），允许被压缩，详情看悬停提示
        self.status_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.status_label.setMinimumWidth(60)
        page_row.addWidget(self.prev_btn)
        page_row.addWidget(self.next_btn)
        page_row.addWidget(self.page_label)
        page_row.addWidget(self.status_label, 1)
        lay.addLayout(page_row)

        self.list = QListWidget()
        self.list.setObjectName("NetResultList")
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        lay.addWidget(self.list, 1)

        # 下载选项
        dl_row = QHBoxLayout()
        dl_row.setSpacing(6)
        dl_row.addWidget(QLabel("下载上限"))
        self.limit_spin = QSpinBox()
        self.limit_spin.setRange(0, 5000)
        self.limit_spin.setValue(0)
        self.limit_spin.setSpecialValueText("全部")
        self.limit_spin.setSuffix(" 章")
        self.limit_spin.setToolTip("0 表示下载全部章节；可先下 20 章试读")
        dl_row.addWidget(self.limit_spin)
        self.toc_btn = QPushButton("刷新目录")
        self.toc_btn.setToolTip(
            "重新抓取选中这本书的章节目录并更新缓存（7 天有效）；\n"
            "平时下载/续传会直接用缓存目录，不用再等慢站解析目录")
        self.toc_btn.setEnabled(False)
        dl_row.addWidget(self.toc_btn)
        self.download_btn = QPushButton("下载选中小说并加入书架")
        self.download_btn.setToolTip("可多选；已经有一本在下载时会自动加入队列")
        self.download_btn.setEnabled(False)
        dl_row.addWidget(self.download_btn, 1)
        lay.addLayout(dl_row)

        # 进度
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        self.progress.setTextVisible(True)
        lay.addWidget(self.progress)

        prog_row = QHBoxLayout()
        prog_row.setSpacing(6)
        self.prog_label = QLabel("")
        self.prog_label.setObjectName("NetStatus")
        self.cancel_btn = QPushButton("取消下载")
        self.cancel_btn.setVisible(False)
        self.min_btn = QPushButton("最小化")
        self.min_btn.setToolTip("最小化到任务栏：下载继续，恢复后自动提示结果")
        prog_row.addWidget(self.prog_label, 1)
        prog_row.addWidget(self.min_btn)
        prog_row.addWidget(self.cancel_btn)
        lay.addLayout(prog_row)

        # 下载任务：队列 / 失败 + 未完成下载
        self.queue_box = QGroupBox("下载任务")
        queue_box_lay = QVBoxLayout(self.queue_box)
        queue_box_lay.setContentsMargins(10, 8, 10, 8)
        queue_box_lay.setSpacing(6)
        self.task_tabs = QTabWidget()

        queue_tab = QWidget()
        queue_lay = QVBoxLayout(queue_tab)
        queue_lay.setContentsMargins(0, 0, 0, 0)
        queue_lay.setSpacing(6)
        self.queue_list = QListWidget()
        self.queue_list.setObjectName("DownloadQueueList")
        self.queue_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.queue_list.setMaximumHeight(82)
        queue_lay.addWidget(self.queue_list)
        queue_row = QHBoxLayout()
        queue_row.setSpacing(6)
        self.queue_info = QLabel("队列为空")
        self.queue_info.setObjectName("NetStatus")
        self.queue_clear_btn = QPushButton("清空队列")
        self.retry_btn = QPushButton("重试选中失败")
        queue_row.addWidget(self.queue_info, 1)
        queue_row.addWidget(self.queue_clear_btn)
        queue_row.addWidget(self.retry_btn)
        queue_lay.addLayout(queue_row)
        self.task_tabs.addTab(queue_tab, "队列 / 失败")

        incomplete_tab = QWidget()
        incomplete_lay = QVBoxLayout(incomplete_tab)
        incomplete_lay.setContentsMargins(0, 0, 0, 0)
        incomplete_lay.setSpacing(6)
        self.incomplete_list = QListWidget()
        self.incomplete_list.setObjectName("DownloadQueueList")
        self.incomplete_list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.incomplete_list.setMaximumHeight(122)
        incomplete_lay.addWidget(self.incomplete_list)
        incomplete_row = QHBoxLayout()
        incomplete_row.setSpacing(6)
        self.incomplete_info = QLabel("未发现未完成任务")
        self.incomplete_info.setObjectName("NetStatus")
        self.incomplete_refresh_btn = QPushButton("刷新")
        self.incomplete_resume_btn = QPushButton("继续下载")
        self.incomplete_delete_btn = QPushButton("删除")
        self.incomplete_open_btn = QPushButton("打开文件夹")
        self.incomplete_resume_btn.setEnabled(False)
        self.incomplete_delete_btn.setEnabled(False)
        self.incomplete_open_btn.setEnabled(False)
        incomplete_row.addWidget(self.incomplete_info, 1)
        incomplete_row.addWidget(self.incomplete_refresh_btn)
        incomplete_row.addWidget(self.incomplete_resume_btn)
        incomplete_row.addWidget(self.incomplete_delete_btn)
        incomplete_row.addWidget(self.incomplete_open_btn)
        incomplete_lay.addLayout(incomplete_row)
        self.task_tabs.addTab(incomplete_tab, "未完成下载")
        queue_box_lay.addWidget(self.task_tabs)
        lay.addWidget(self.queue_box)

        self.search_btn.clicked.connect(lambda: self.do_search(1))
        self.edit.returnPressed.connect(lambda: self.do_search(1))
        self.prev_btn.clicked.connect(lambda: self.do_search(max(1, self.page - 1)))
        self.next_btn.clicked.connect(lambda: self.do_search(self.page + 1))
        self.list.itemSelectionChanged.connect(self._on_selection)
        self.list.itemDoubleClicked.connect(lambda _item: self.do_download())
        self.toc_btn.clicked.connect(self._refresh_toc)
        self.download_btn.clicked.connect(self.do_download)
        self.cancel_btn.clicked.connect(self.cancel_download)
        self.min_btn.clicked.connect(self.showMinimized)
        self.queue_clear_btn.clicked.connect(self.clear_queue)
        self.retry_btn.clicked.connect(self.retry_failed)
        self.queue_list.itemSelectionChanged.connect(self._on_queue_selection)
        self.incomplete_refresh_btn.clicked.connect(self._refresh_incomplete)
        self.incomplete_list.itemSelectionChanged.connect(
            self._on_incomplete_selection)
        self.incomplete_list.itemDoubleClicked.connect(
            lambda _item: self._resume_incomplete())
        self.incomplete_resume_btn.clicked.connect(self._resume_incomplete)
        self.incomplete_delete_btn.clicked.connect(self._delete_incomplete)
        self.incomplete_open_btn.clicked.connect(self._open_incomplete_folder)
        self.task_tabs.currentChanged.connect(
            lambda _index: self._refresh_incomplete())
        self.source_combo.currentIndexChanged.connect(self._on_source_changed)

        self._on_source_changed()
        self._refresh_incomplete()

    # ---- 辅助 ----

    def current_source(self):
        return get_source(self.source_combo.currentData())

    def _is_aggregate(self):
        return self.source_combo.currentData() == AGGREGATE_KEY

    def _search_running(self):
        return self.search_thread is not None or self.search_all_thread is not None

    # ---- 搜索历史 ----

    def _refresh_history_combo(self):
        """把历史关键词刷进下拉框，同时保留输入框里正在输入的文字。"""
        items = load_search_history()
        text = self.edit.text()
        self.keyword_combo.blockSignals(True)
        self.keyword_combo.clear()
        self.keyword_combo.addItems(items)
        self.keyword_combo.setCurrentIndex(-1)
        self.keyword_combo.setEditText(text)
        self.keyword_combo.blockSignals(False)
        self.history_btn.setEnabled(bool(items))

    def _remember_keyword(self, keyword):
        items = remember_search(keyword)
        self._refresh_history_combo()
        self.history_btn.setEnabled(bool(items))

    def _clear_search_history(self):
        clear_search_history()
        self._refresh_history_combo()

    def _source_for_hit(self, hit):
        """结果条目所属的书源（聚合搜索时每条结果来自不同书源）。"""
        key = getattr(hit, "source_key", "") or self.source_combo.currentData()
        if key == AGGREGATE_KEY:
            key = "bqg9"
        return get_source(key)

    # ---- 刷新目录（跳过目录缓存重抓一份，下次下载直接用） ----

    def _update_toc_button(self):
        rows = self._selected_rows()
        ok = len(rows) == 1 and self._toc_thread is None and not self._search_running()
        if ok:
            src = self._source_for_hit(self.hits[rows[0]])
            ok = not getattr(src, "supports_direct_download", False)
        self.toc_btn.setEnabled(bool(ok))

    def _refresh_toc(self):
        if self._toc_thread is not None:
            return
        rows = self._selected_rows()
        if len(rows) != 1 or not self.hits:
            return
        row = rows[0]
        hit = self.hits[row]
        src = self._source_for_hit(hit)
        if getattr(src, "supports_direct_download", False):
            self.prog_label.setText("%s 是整本文件型书源，没有章节目录可刷新" % src.name)
            return
        self._toc_row = row
        self.toc_btn.setEnabled(False)
        self.toc_btn.setText("刷新中…")
        self.prog_label.setText("正在刷新目录：《%s》…" % (hit.title or ""))
        thread = TocRefreshThread(src, getattr(hit, "url", "") or "", self)
        thread.done.connect(self._on_toc_refresh_done)
        self._toc_thread = thread
        thread.start()

    def _on_toc_refresh_done(self, ok, title, count, message):
        thread = self._toc_thread
        self._toc_thread = None
        if thread is not None:
            try:
                thread.wait(500)
            except Exception:
                pass
        self.toc_btn.setText("刷新目录")
        if ok:
            row = self._toc_row
            if 0 <= row < len(self.hits):
                hit = self.hits[row]
                hit.extra["chapters"] = int(count)
                item = self.list.item(row)
                if item is not None:
                    item.setText(self._hit_row_text(hit))
                    item.setToolTip(self._hit_tooltip(hit))
            text = ("目录已刷新：《%s》共 %d 章（已缓存，下载时直接用）"
                    % (title or "未命名", int(count)))
            if message:
                text += "；目录自检：%s" % message
            self.prog_label.setText(text)
        else:
            self.prog_label.setText("刷新目录失败：%s" % message)
        self._update_toc_button()

    def _cancel_aggregate(self):
        t = self.search_all_thread
        self.search_all_thread = None
        self._agg_wait = {}
        if t is None:
            return
        try:
            t.cancel()
        except Exception:
            pass
        _orphan_qthread(t, 800)

    def _on_source_changed(self, *args):
        aggregate = self._is_aggregate()
        if aggregate:
            self.setWindowTitle("网络搜书 - 全部书源（聚合）")
        else:
            self.setWindowTitle("网络搜书 - %s" % self.current_source().name)
        self._cancel_aggregate()
        self._enrich_seq += 1
        self._stop_enrich()
        self.hits = []
        self._agg_results = {}
        self.page = 1
        self.total_pages = 1
        self.list.clear()
        self.page_label.setText("第 1 / 1 页")
        self.status_label.setText("")
        self.status_label.setToolTip("")
        self.download_btn.setEnabled(False)
        self.prev_btn.setEnabled(False)
        self.next_btn.setEnabled(False)
        if aggregate:
            self.limit_spin.setEnabled(True)
            self.limit_spin.setSpecialValueText("全部")
        else:
            direct = getattr(self.current_source(), "supports_direct_download", False)
            self.limit_spin.setEnabled(not direct)
            self.limit_spin.setSpecialValueText("整本" if direct else "全部")
        self._update_download_button()
        self._update_toc_button()

    def _selected_rows(self):
        rows = sorted(self.list.row(it) for it in self.list.selectedItems())
        if not rows:
            row = self.list.currentRow()
            if row >= 0:
                rows = [row]
        return [r for r in rows if 0 <= r < len(self.hits)]

    def _on_selection(self):
        rows = self._selected_rows()
        self.download_btn.setEnabled(bool(rows) and not self._search_running())
        self._update_download_button()
        self._update_toc_button()

    def _update_download_button(self):
        rows = self._selected_rows()
        direct = False
        if rows:
            direct = all(
                getattr(self._source_for_hit(self.hits[r]),
                        "supports_direct_download", False)
                for r in rows)
        elif not self._is_aggregate():
            direct = getattr(self.current_source(), "supports_direct_download", False)
        if self.download_thread is not None:
            text = "加入下载队列"
        else:
            n = len(rows)
            if n > 1:
                text = "下载选中的 %d 本" % n
            elif direct:
                text = "下载整本 TXT 并加入书架"
            else:
                text = "下载选中小说并加入书架"
        self.download_btn.setText(text)

    def _queue_jobs(self):
        return self.queue_list

    def _refresh_queue(self):
        self.queue_list.blockSignals(True)
        self.queue_list.clear()
        for job in self.download_queue:
            item = QListWidgetItem("待下载 · %s" % job.get("title", ""))
            item.setToolTip(job.get("book_url", ""))
            item.setData(Qt.UserRole, ("queue", job))
            self.queue_list.addItem(item)
        for entry in self.failed_jobs:
            job = entry["job"]
            failures = entry.get("failed") or []
            if failures:
                detail = "第 %s 章" % failures[0][0]
                err = failures[0][2]
                text = "失败 · %s · %s：%s" % (job.get("title", ""), detail, err)
            else:
                text = "失败 · %s：%s" % (job.get("title", ""),
                                         entry.get("error", "下载失败"))
            item = QListWidgetItem(text)
            item.setToolTip(job.get("book_url", ""))
            item.setData(Qt.UserRole, ("failed", job))
            self.queue_list.addItem(item)
        if self.download_thread is not None and self.active_job:
            self.queue_info.setText("正在下载：%s · 队列 %d · 失败 %d"
                                    % (self.active_job.get("title", ""),
                                       len(self.download_queue), len(self.failed_jobs)))
        else:
            self.queue_info.setText("队列 %d · 失败 %d"
                                    % (len(self.download_queue), len(self.failed_jobs)))
        self.queue_clear_btn.setEnabled(bool(self.download_queue))
        self.queue_list.blockSignals(False)
        self._on_queue_selection()

    def _on_queue_selection(self):
        selected = [self.queue_list.item(i) for i in range(self.queue_list.count())
                    if self.queue_list.item(i).isSelected()]
        self.retry_btn.setEnabled(any(
            item.data(Qt.UserRole) and item.data(Qt.UserRole)[0] == "failed"
            for item in selected))

    def clear_queue(self):
        for job in self.download_queue:
            path = job.get("path")
            if path:
                self._incomplete_active.discard(
                    os.path.normcase(os.path.abspath(path)))
        self.download_queue = []
        self._refresh_queue()
        self._update_download_button()
        self._refresh_incomplete()

    # ---- 未完成下载 ----

    @staticmethod
    def _norm_path(path):
        return os.path.normcase(os.path.abspath(path))

    def _current_incomplete(self):
        item = self.incomplete_list.currentItem()
        return item.data(Qt.UserRole) if item is not None else None

    def _incomplete_text(self, data):
        key = data.get("source_key") or ""
        src = BOOK_SOURCES.get(key)
        source = src.name if src else "来源未知"
        kind = data.get("kind")
        if kind == "chapters":
            progress = "%d/%d 章" % (data.get("next_index", 0),
                                     data.get("total", 0))
            if int(data.get("missing", 0) or 0) > 0:
                progress += "（已跳过 %d 章，继续下载后可补下）" % int(data["missing"])
        elif kind == "file":
            progress = "整本" if data.get("resumable", True) else "整本（不支持续传）"
        elif kind == "missing":
            progress = "缺失 %d 章" % int(data.get("missing", 0) or 0)
        else:
            progress = "临时文件"
        size = self._fmt_size(data.get("size", 0))
        mtime = time.strftime("%m-%d %H:%M", time.localtime(data.get("mtime", 0)))
        stale = ""
        if time.time() - float(data.get("mtime", 0)) > 7 * 86400:
            stale = " · 超过 7 天"
        return "%s  |  %s  |  %s  |  %s  |  %s%s" % (
            data.get("title", "未命名"), source, progress, size, mtime, stale)

    def _refresh_incomplete(self, keep_dest=None):
        folder = self._download_folder()
        if not folder:
            self.incomplete_items = []
            self.incomplete_list.clear()
            self.incomplete_info.setText("没有可扫描的书架文件夹")
            self.task_tabs.setTabText(1, "未完成下载")
            return
        current = self._current_incomplete() or {}
        if keep_dest is None:
            keep_dest = current.get("dest") or ""
        items = scan_incomplete_downloads(folder)
        self.incomplete_items = []
        self.incomplete_list.blockSignals(True)
        self.incomplete_list.clear()
        total_size = 0
        select_row = -1
        for data in items:
            dest = data.get("dest") or ""
            if dest and self._norm_path(dest) in self._incomplete_active:
                continue
            item = QListWidgetItem(self._incomplete_text(data))
            item.setData(Qt.UserRole, data)
            tip = ["%s" % data.get("title", "未命名"), data.get("book_url", ""),
                   "最后修改：%s" % time.strftime(
                       "%Y-%m-%d %H:%M:%S", time.localtime(data.get("mtime", 0)))]
            if data.get("last_error"):
                tip.append("上次失败原因：%s" % data["last_error"])
            tip.append("临时文件：\n%s" % "\n".join(data.get("paths") or []))
            item.setToolTip("\n".join(tip))
            self.incomplete_list.addItem(item)
            if keep_dest and self._norm_path(dest) == self._norm_path(keep_dest):
                select_row = self.incomplete_list.count() - 1
            self.incomplete_items.append(data)
            total_size += int(data.get("size", 0) or 0)
        if select_row >= 0:
            # 刷新后保留原来的选中项，补下失败后按钮仍是“补下缺失章节”，不用再点一次列表
            self.incomplete_list.setCurrentRow(select_row)
        self.incomplete_list.blockSignals(False)
        self.task_tabs.setTabText(
            1, "未完成下载 (%d)" % len(self.incomplete_items))
        if self.incomplete_items:
            self.incomplete_info.setText(
                "共 %d 个 · %s" % (len(self.incomplete_items),
                                   self._fmt_size(total_size)))
        else:
            self.incomplete_info.setText("未发现未完成任务")
        self._on_incomplete_selection()

    def _on_incomplete_selection(self):
        data = self._current_incomplete()
        key = (data or {}).get("source_key") or ""
        can_resume = bool(
            data
            and data.get("kind") in ("chapters", "file", "missing")
            and data.get("book_url")
            and key in BOOK_SOURCES
        )
        self.incomplete_resume_btn.setEnabled(can_resume)
        self.incomplete_resume_btn.setText(
            "补下缺失章节" if (data or {}).get("kind") == "missing" else "继续下载")
        self.incomplete_delete_btn.setEnabled(bool(data))
        self.incomplete_open_btn.setEnabled(bool(data))

    def _resume_incomplete(self):
        data = self._current_incomplete()
        if not data:
            return
        if data.get("kind") == "missing":
            self._fix_missing(data)
            return
        key = data.get("source_key") or source_key_for_url(data.get("book_url", ""))
        if key not in BOOK_SOURCES or not data.get("book_url"):
            QMessageBox.information(
                self, "无法继续",
                "这条断点没有记录书源或书籍地址，只能打开文件夹手动处理，"
                "或删除临时文件后重新搜索下载。")
            return
        dest = data.get("dest")
        if not dest:
            return
        job = {
            "source": BOOK_SOURCES[key],
            "book_url": data["book_url"],
            "title": data.get("title") or "未命名",
            "author": "",
            "folder": data.get("folder") or self._download_folder(),
            "limit": int(data.get("limit", 0) or 0),
            "direct": data.get("kind") == "file",
            "path": dest,
            "retry": True,
        }
        self._incomplete_active.add(self._norm_path(dest))
        if self.download_thread is None:
            self._start_job(job)
        else:
            self.download_queue.append(job)
            self.prog_label.setText("已加入下载队列：%s" % job["title"])
            self._refresh_queue()
        self._refresh_incomplete()

    def _fix_missing(self, data):
        """补下已跳过（缺失）的章节：把占位标记替换回正文。"""
        if self._missing_thread is not None:
            self.prog_label.setText("正在补下缺失章节，请稍候…")
            return
        if self.download_thread is not None:
            QMessageBox.information(self, "正在下载", "请等待当前下载完成后再补下缺失章节。")
            return
        dest = data.get("dest") or ""
        key = data.get("source_key") or source_key_for_url(data.get("book_url", ""))
        if key not in BOOK_SOURCES or not dest:
            QMessageBox.information(
                self, "无法补下",
                "这条记录没有可用的书源，无法自动补下；可删除该记录后重新下载。")
            return
        self._incomplete_active.add(self._norm_path(dest))
        self.cancel_btn.setEnabled(True)
        self.cancel_btn.setVisible(True)
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)
        self.progress.setValue(0)
        self.prog_label.setText("正在补下缺失章节：%s" % (data.get("title") or ""))
        thread = MissingFixThread(dest, BOOK_SOURCES[key], self)
        thread.progress.connect(self.on_progress)
        thread.done.connect(self._on_missing_done)
        self._missing_dest = dest
        self._missing_thread = thread
        thread.start()

    def _on_missing_done(self, ok, message):
        thread = self._missing_thread
        self._missing_thread = None
        dest = getattr(self, "_missing_dest", "")
        if dest:
            self._incomplete_active.discard(self._norm_path(dest))
        if thread is not None:
            try:
                thread.wait(500)
            except Exception:
                pass
        self._reset_download_ui()
        self._refresh_incomplete(keep_dest=dest)
        self.prog_label.setText((message or "").split("\n")[0])
        title = "补下完成" if ok else "补下未完成"
        if ok:
            self.shelf_rescan_timer.start()
        if self._is_background():
            self._pending_notices.append(("info" if ok else "warning", title, message))
        elif ok:
            QMessageBox.information(self, title, message)
        else:
            QMessageBox.warning(self, title,
                                "%s\n\n缺失清单已保留，可稍后再次点击“补下缺失章节”。" % message)

    def _delete_incomplete(self):
        data = self._current_incomplete()
        if not data:
            return
        dest = data.get("dest") or ""
        if dest and self._norm_path(dest) in self._incomplete_active:
            QMessageBox.information(self, "正在下载", "该任务正在下载，请先取消下载。")
            return
        if QMessageBox.question(
                self, "删除未完成下载",
                "确定删除“%s”的临时文件吗？\n\n"
                "不会删除已经完成的 .txt / .epub，也不会影响其他书籍。"
                % data.get("title", "未命名"),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No) != QMessageBox.Yes:
            return
        removed = remove_incomplete_download(data)
        self.status_label.setText("已删除 %d 个临时文件" % removed)
        self._refresh_incomplete()

    def _open_incomplete_folder(self):
        data = self._current_incomplete()
        folder = (data or {}).get("folder") or self._download_folder()
        if folder and os.path.isdir(folder):
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    def _add_failed_job(self, job, failed=None, error=""):
        entry = {"job": job, "failed": failed or [], "error": error}
        for i, old in enumerate(self.failed_jobs):
            if old.get("job") is job:
                self.failed_jobs[i] = entry
                break
        else:
            self.failed_jobs.append(entry)

    def _remove_failed_job(self, job):
        self.failed_jobs = [e for e in self.failed_jobs if e.get("job") is not job]

    def _hit_row_text(self, hit):
        parts = []
        if self._is_aggregate():
            parts.append("[%s]" % source_short_name(self._source_for_hit(hit)))
        parts.append(hit.title)
        if hit.author:
            parts.append(hit.author)
        if hit.status:
            parts.append(hit.status)
        if hit.size:
            parts.append(hit.size)
        chapters = hit.extra.get("chapters") if isinstance(hit.extra, dict) else None
        if chapters:
            parts.append("%s章" % chapters)
        return "   ·   ".join(parts)

    def _hit_tooltip(self, hit):
        lines = [hit.title]
        if self._is_aggregate():
            lines.append("来源：%s" % source_short_name(self._source_for_hit(hit)))
            also = hit.extra.get("also") if isinstance(hit.extra, dict) else None
            if also:
                lines.append("其他书源也有：%s" % "、".join(also))
        if hit.author:
            lines.append("作者：%s" % hit.author)
        if hit.status:
            lines.append("状态：%s" % hit.status)
        if hit.size:
            lines.append("TXT 大小：%s" % hit.size)
        chapters = hit.extra.get("chapters") if isinstance(hit.extra, dict) else None
        if chapters:
            lines.append("目录：%s 章（已缓存）" % chapters)
        if hit.latest:
            lines.append("最新章节：%s" % hit.latest)
        lines.append(hit.url)
        return "\n".join(lines)

    def _render_hits(self):
        self.list.clear()
        for row, hit in enumerate(self.hits):
            item = QListWidgetItem(self._hit_row_text(hit))
            item.setData(Qt.UserRole, row)
            item.setToolTip(self._hit_tooltip(hit))
            self.list.addItem(item)
        self._update_toc_button()
        if self._is_aggregate():
            self.page_label.setText("聚合（仅第一页）")
            self.prev_btn.setEnabled(False)
            self.next_btn.setEnabled(False)
            return
        self.page_label.setText("第 %d / %d 页" % (self.page, self.total_pages))
        src = self.current_source()
        self.prev_btn.setEnabled(src.supports_paging and self.page > 1)
        self.next_btn.setEnabled(src.supports_paging and self.page < self.total_pages)

    # ---- 搜索 ----

    def do_search(self, page=1):
        keyword = self.edit.text().strip()
        if not keyword:
            self.edit.setFocus()
            return
        if self._search_running():
            return
        if int(page) == 1:
            self._remember_keyword(keyword)

        self.page = int(page)
        self.hits = []
        self.list.clear()
        self.download_btn.setEnabled(False)
        self._search_started = time.time()
        self.search_timer.start()
        self.search_btn.setEnabled(False)
        self.search_btn.setText("搜索中…")
        self.prev_btn.setEnabled(False)
        self.next_btn.setEnabled(False)

        if self._is_aggregate():
            self._agg_results = {}
            self._agg_wait = {}
            self.total_pages = 1
            self.page = 1
            self._render_agg_status()
            thread = SearchAllThread(keyword, enabled_sources(), self)
            thread.one.connect(self._on_agg_one)
            thread.done.connect(self._on_agg_done)
            thread.waiting.connect(self._on_agg_wait)
            self.search_all_thread = thread
            thread.start()
            return

        self._search_wait_msg = ""
        self.status_label.setText("正在搜索…")
        self.search_thread = SearchThread(self.current_source(), keyword, self.page, self)
        self.search_thread.done.connect(self.on_search_done)
        self.search_thread.waiting.connect(self._on_search_wait)
        self.search_thread.start()

    def _on_search_wait(self, message):
        """站点限流/退避时的等待提示：一直显示到搜索结束。"""
        if self.search_thread is None:
            return
        self._search_wait_msg = str(message or "")
        self.status_label.setText("正在搜索：%s" % self._search_wait_msg)

    def _on_agg_wait(self, key, message):
        if self.search_all_thread is None:
            return
        self._agg_wait[key] = str(message or "")
        self._render_agg_status(int(time.time() - self._search_started))

    def _tick_search(self):
        if not self._search_running():
            self.search_timer.stop()
            return
        secs = int(time.time() - self._search_started)
        if self._is_aggregate():
            self._render_agg_status(secs)
        elif self._search_wait_msg:
            self.status_label.setText("正在搜索：%s（已 %d 秒）"
                                      % (self._search_wait_msg, secs))
        else:
            self.status_label.setText("正在搜索…（已 %d 秒，站点较慢时需等待）" % secs)

    def on_search_done(self, ok, result, message):
        self.search_timer.stop()
        self.search_thread = None
        self._search_wait_msg = ""
        self.search_btn.setEnabled(True)
        self.search_btn.setText("搜索")
        if ok and result is not None:
            self.hits = result.hits
            keyword = self.edit.text().strip()
            exact = [h for h in self.hits if h.title.strip() == keyword]
            if exact:  # 与关键词完全同名的书排在最前，避免下错本
                self.hits = exact + [h for h in self.hits if h.title.strip() != keyword]
            self.total_pages = result.total_pages
            self.page = result.page
            self._render_hits()
            if self.hits:
                self.status_label.setText("找到 %d 条结果" % len(self.hits))
                self._start_enrich()
            else:
                self.status_label.setText("没有搜到，换个关键词或换书源试试")
        else:
            self.status_label.setText("搜索失败：%s" % message)

    # ---- 聚合搜索（并发多书源） ----

    def _on_agg_one(self, key, ok, page, message, elapsed):
        if self.search_all_thread is None:
            return
        self._agg_wait.pop(key, None)
        self._agg_results[key] = (bool(ok), page if ok else None,
                                  message or "", float(elapsed or 0.0))
        self._rebuild_aggregate_hits()
        self._render_agg_status(
            int(time.time() - self._search_started) if self.search_all_thread else None)

    def _on_agg_done(self):
        if self.search_all_thread is None:
            return
        self.search_timer.stop()
        self.search_all_thread = None
        self._agg_wait = {}
        self.search_btn.setEnabled(True)
        self.search_btn.setText("搜索")
        self._rebuild_aggregate_hits()
        self._render_agg_status(None)
        if not self.hits:
            self.status_label.setText("聚合搜索没有找到结果；可换个关键词或换单个书源重试")
        else:
            self._start_enrich()
        self._update_download_button()

    @staticmethod
    def _norm_hit_text(text):
        return re.sub(r"[\s\W_]+", "", text or "").lower()

    def _rebuild_aggregate_hits(self):
        """按书源顺序合并结果：书名相同且作者不冲突的视为同一本。"""
        merged = []
        buckets = {}
        for src in BOOK_SOURCES.values():
            item = self._agg_results.get(src.key)
            if not item or not item[0] or item[1] is None:
                continue
            for hit in item[1].hits:
                try:
                    hit.source_key = src.key
                except Exception:
                    continue
                title_key = self._norm_hit_text(hit.title)
                author_key = self._norm_hit_text(hit.author)
                bucket = buckets.setdefault(title_key, [])
                same = None
                for old in bucket:
                    old_author = self._norm_hit_text(old.author)
                    if not author_key or not old_author or author_key == old_author:
                        same = old
                        break
                if same is not None:
                    also = same.extra.setdefault("also", [])
                    sname = source_short_name(src)
                    if sname not in also:
                        also.append(sname)
                    continue
                bucket.append(hit)
                merged.append(hit)
        self.hits = merged
        self._render_hits()

    def _render_agg_status(self, secs=None):
        total = len(enabled_sources())
        oks = [(k, v) for k, v in self._agg_results.items() if v[0]]
        fails = [(k, v) for k, v in self._agg_results.items() if not v[0]]
        if self.search_all_thread is not None:
            head = "聚合搜索 %d/%d · 找到 %d 本 · ✔%d ✘%d" % (
                len(self._agg_results), total, len(self.hits), len(oks), len(fails))
            if secs:
                head += " · %d 秒" % secs
            waiting = [(k, m) for k, m in self._agg_wait.items()
                       if k not in self._agg_results]
            if waiting:
                head += " · 等待：%s" % "、".join(
                    "%s（限流）" % source_short_name(get_source(k))
                    for k, _m in waiting)
        else:
            head = "聚合结果 %d 本 · ✔%d ✘%d" % (len(self.hits), len(oks), len(fails))
        self.status_label.setText(head)
        health = load_source_health()
        lines = []
        for key, (ok, _page, msg, elapsed) in self._agg_results.items():
            name = source_short_name(get_source(key))
            line = "%s：%s" % (name, ("正常，%.1fs" % elapsed) if ok
                                else ("失败" + ("（%s）" % msg if msg else "")))
            item = health.get(key)
            if not ok and isinstance(item, dict) and item.get("ok") is False:
                line += "；上次检测也不可用"
            elif (not ok and isinstance(item, dict) and item.get("ok")
                  and item.get("verified") is False):
                line += "；上次仅检测到连通"
            lines.append(line)
        for key, msg in self._agg_wait.items():
            if key in self._agg_results:
                continue
            lines.append("%s：%s" % (source_short_name(get_source(key)), msg))
        self.status_label.setToolTip("\n".join(lines))

    def _start_enrich(self):
        """整本型书源：后台补抓书籍页，把 TXT 大小/完本状态填进列表。"""
        if not self.hits:
            return
        groups = []
        if self._is_aggregate():
            buckets = {}
            for i, hit in enumerate(self.hits):
                src = self._source_for_hit(hit)
                if not getattr(src, "supports_direct_download", False):
                    continue
                entry = buckets.get(src.key)
                if entry is None:
                    entry = buckets[src.key] = (src, [], [])
                entry[1].append(hit)
                entry[2].append(i)
            groups = [(src, hits, idxs) for src, hits, idxs in buckets.values()]
        else:
            src = self.current_source()
            if getattr(src, "supports_direct_download", False):
                groups = [(src, list(self.hits), list(range(len(self.hits))))]
        if not groups:
            return
        self._stop_enrich()
        self._enrich_seq += 1
        seq = self._enrich_seq
        for src, hits, idxs in groups:
            t = BookInfoEnrichThread(src, hits, self)
            t.hit_done.connect(
                lambda i, size, status, seq=seq, idxs=idxs:
                self._on_hit_enriched(seq, idxs[i] if 0 <= i < len(idxs) else -1,
                                      size, status))
            self.enrich_threads.append(t)
            t.start()

    def _on_hit_enriched(self, seq, index, size, status):
        if seq != self._enrich_seq or not (0 <= index < len(self.hits)):
            return
        hit = self.hits[index]
        if size:
            hit.size = size
        if status:
            hit.status = status
        item = self.list.item(index)
        if item is not None:
            item.setText(self._hit_row_text(hit))
            item.setToolTip(self._hit_tooltip(hit))

    def _stop_enrich(self):
        threads = list(getattr(self, "enrich_threads", []) or [])
        self.enrich_threads = []
        for t in threads:
            t.cancel()
            try:
                t.hit_done.disconnect()
            except (RuntimeError, TypeError):
                pass
            if not t.wait(1200):
                t.setParent(None)
                _orphan_threads.append(t)
                t.finished.connect(lambda t=t: _orphan_threads.remove(t)
                if t in _orphan_threads else None)

    # ---- 下载 ----

    def _download_folder(self):
        folder = SETTINGS.value("shelf/folder", "", type=str)
        if not folder or not os.path.isdir(folder):
            # 不要把下载目录放在 exe 旁边：exe 可能在 Program Files 等只读位置
            folder = default_shelf_dir()
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as e:
            QMessageBox.warning(self, "无法写入", str(e))
            return ""
        return folder

    def _make_job(self, row):
        hit = self.hits[row]
        src = self._source_for_hit(hit)
        direct = getattr(src, "supports_direct_download", False)
        folder = self._download_folder()
        if not folder:
            return None
        return {
            "source": src,
            "book_url": hit.url,
            "title": hit.title,
            "author": hit.author,
            "folder": folder,
            "limit": 0 if direct else self.limit_spin.value(),
            "direct": direct,
            "path": "",
            "retry": False,
        }

    def do_download(self):
        if self._search_running() or self._missing_thread is not None:
            return
        rows = self._selected_rows()
        if not rows:
            return
        jobs = [self._make_job(r) for r in rows]
        jobs = [j for j in jobs if j]
        if not jobs:
            return
        if self.download_thread is None:
            self._start_job(jobs[0])
            self.download_queue.extend(jobs[1:])
        else:
            self.download_queue.extend(jobs)
            self.prog_label.setText("已加入队列：%d 本" % len(jobs))
        self.list.clearSelection()
        self._refresh_queue()
        self._update_download_button()

    def _start_job(self, job):
        path = job.get("path")
        if not path:
            src = job["source"]
            safe_title = safe_filename(job["title"])
            if job["direct"]:
                safe_title = safe_filename(
                    safe_title + getattr(src, "download_suffix", ""))
            path = self._unique_path(job["folder"], safe_title)
            job["path"] = path
        if path:
            self._incomplete_active.add(
                os.path.normcase(os.path.abspath(path)))
        self.active_job = job
        self._download_path = path
        self.cancel_btn.setEnabled(True)
        self.cancel_btn.setVisible(True)
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)
        self.progress.setValue(0)
        self.prog_label.setText("准备下载：%s" % job["title"])
        self.search_btn.setEnabled(False)
        self.source_combo.setEnabled(False)
        self.list.setEnabled(True)
        self._update_download_button()

        if job["direct"]:
            self._direct_mode = True
            self.download_thread = FileDownloadThread(
                job["source"], job["book_url"], job["title"], path, self)
        else:
            self._direct_mode = False
            self.download_thread = DownloadThread(
                job["source"], job["book_url"], job["title"], path,
                job["limit"], self, author=job["author"])
        self.download_thread.progress.connect(self.on_progress)
        self.download_thread.done.connect(self.on_download_done)
        self._refresh_queue()
        self.download_thread.start()

    def _start_next_job(self):
        if self.download_thread is not None or not self.download_queue:
            return
        job = self.download_queue.pop(0)
        self._start_job(job)

    def _reset_download_ui(self):
        self.download_thread = None
        self.active_job = None
        self.cancel_btn.setVisible(False)
        self.progress.setVisible(False)
        self.search_btn.setEnabled(True)
        self.source_combo.setEnabled(True)
        self.list.setEnabled(True)
        self.download_btn.setEnabled(bool(self._selected_rows())
                                     and not self._search_running())
        self._update_download_button()
        self._refresh_queue()

    def _unique_path(self, folder, base):
        path = os.path.join(folder, base + ".txt")
        n = 2
        while os.path.exists(path):
            path = os.path.join(folder, "%s (%d).txt" % (base, n))
            n += 1
        return path

    @staticmethod
    def _fmt_size(n):
        if n >= 1048576:
            return "%.2f MB" % (n / 1048576.0)
        if n >= 1024:
            return "%.0f KB" % (n / 1024.0)
        return "%d B" % n

    def on_progress(self, done, total, title):
        if self._direct_mode:
            if total > 0:
                pct = max(0, min(100, int(done * 100 / total)))
                self.progress.setRange(0, 100)
                self.progress.setValue(pct)
                self.progress.setFormat("%d%%" % pct)
                self.prog_label.setText("下载中 %s / %s（%d%%）：%s"
                                        % (self._fmt_size(done), self._fmt_size(total),
                                           pct, title))
            else:
                self.prog_label.setText("下载中 %s：%s" % (self._fmt_size(done), title))
            return
        if total > 0:
            self.progress.setRange(0, total)
            self.progress.setValue(done)
            self.progress.setFormat("%d / %d" % (done, total))
            self.prog_label.setText("下载中 %d/%d：%s" % (done, total, title))
        else:
            self.prog_label.setText(title)

    def on_download_done(self, ok, message):
        thread = self.download_thread
        job = self.active_job
        failures = list(getattr(thread, "failed_chapters", []) or [])
        if job is not None and job.get("path"):
            self._incomplete_active.discard(self._norm_path(job["path"]))
        self.download_thread = None
        self.active_job = None
        self._direct_mode = False

        if not ok and job is not None and "已取消" not in (message or ""):
            self._add_failed_job(job, failures, "" if failures else message)
        elif ok and job is not None:
            self._remove_failed_job(job)

        if ok:
            self.shelf_rescan_timer.start()

        first_line = (message.split("\n")[0] if message else "")
        self.prog_label.setText(first_line)
        self._refresh_queue()
        self._refresh_incomplete()

        if self.download_queue:
            # 队列还有任务：保持搜索/书源锁定，稍后自动开始
            self.cancel_btn.setVisible(False)
            self.progress.setVisible(False)
            self.download_btn.setEnabled(False)
            QTimer.singleShot(0, self._start_next_job)
            return

        self._reset_download_ui()

        if ok:
            if self.failed_jobs:
                self.prog_label.setText(
                    "下载完成，但还有 %d 个失败任务可重试" % len(self.failed_jobs))
                return
            notice = ("下载完成", "已保存到书架文件夹：\n%s\n\n%s"
                      % (self._download_path, message))
            if not self._is_background():
                QMessageBox.information(self, "下载完成", notice[1])
                self.accept()
            else:
                self._pending_notices.append(("info",) + notice)
                self.prog_label.setText("下载完成（窗口在后台，回来后提示）")
        else:
            self.prog_label.setText(
                "下载失败；失败章节已放入面板，可选中后重试")

    def _rescan_shelf(self):
        shelf = self._shelf_page()
        if shelf is not None:
            shelf.rescan.emit()

    def retry_failed(self):
        jobs = []
        for item in self.queue_list.selectedItems():
            data = item.data(Qt.UserRole)
            if data and data[0] == "failed":
                jobs.append(data[1])
        if not jobs:
            return
        for job in jobs:
            self._remove_failed_job(job)
            job["retry"] = True
            job["failed"] = []
            if self.download_thread is None:
                self._start_job(job)
            else:
                self.download_queue.insert(0, job)
        self._refresh_queue()

    def _is_background(self):
        """窗口被老板键隐藏或最小化时，视为后台运行。"""
        return (not self.isVisible()) or self.isMinimized()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.WindowStateChange:
            if not self.isMinimized() and self._pending_notices:
                QTimer.singleShot(0, self._flush_notices)

    def showEvent(self, event):
        super().showEvent(event)
        self._refresh_incomplete()
        if self._pending_notices:
            QTimer.singleShot(0, self._flush_notices)

    def _shelf_page(self):
        """书架页在主窗口下；兼容旧的 ShelfPage 直连父窗口写法。"""
        p = self.parent() or getattr(self, "_owner_window", None)
        if p is not None and hasattr(p, "rescan"):
            return p
        if p is not None and hasattr(p, "side_panel"):
            return getattr(p.side_panel, "shelf_page", None)
        return None

    def _flush_notices(self):
        notices = self._pending_notices
        self._pending_notices = []
        for kind, title, text in notices:
            if kind == "info":
                QMessageBox.information(self, title, text)
            else:
                QMessageBox.warning(self, title, text)

    def cancel_download(self):
        if self._missing_thread is not None:
            self._missing_thread.cancel()
            self.cancel_btn.setEnabled(False)
            self.prog_label.setText("正在取消补下…")
            return
        if self.download_thread is not None:
            for job in self.download_queue:
                path = job.get("path")
                if path:
                    self._incomplete_active.discard(
                        os.path.normcase(os.path.abspath(path)))
            self.download_queue = []
            self.download_thread.cancel()
            self.cancel_btn.setEnabled(False)
            self.prog_label.setText("正在取消…（队列已清空）")

    def closeEvent(self, event):
        self.search_timer.stop()
        self._stop_enrich()
        if self.search_thread is not None:
            t = self.search_thread
            self.search_thread = None
            _orphan_qthread(t, 800)
        self._cancel_aggregate()
        if self._toc_thread is not None:
            t = self._toc_thread
            self._toc_thread = None
            try:
                t.cancel()
            except Exception:
                pass
            _orphan_qthread(t, 800)
        if self._missing_thread is not None:
            t = self._missing_thread
            self._missing_thread = None
            try:
                t.cancel()
            except Exception:
                pass
            _orphan_qthread(t, 800)
        self.download_queue = []
        self.failed_jobs = []
        self.shelf_rescan_timer.stop()
        if self.download_thread is not None:
            t = self.download_thread
            self.download_thread = None
            try:
                t.cancel()
            except Exception:
                pass
            _orphan_qthread(t, 1500)
        super().closeEvent(event)
