"""Display the extensions loaded at startup."""
from PySide6.QtWidgets import QLabel, QListWidget, QListWidgetItem, QVBoxLayout, QWidget
from PySide6.QtCore import QSize

from src.ui.theme import icon
from src.ui.widgets.common import Card, PageHeader


class PluginsTab(QWidget):
    def __init__(self, manager=None, parent=None):
        super().__init__(parent)
        self.setObjectName("page")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 24)
        lay.setSpacing(18)
        header = PageHeader("扩展管理", "查看内置功能和启动时加载的本地 Python 插件。")
        self.status = header.add(QLabel())
        self.status.setObjectName("stateBadge")
        lay.addWidget(header)
        box = Card("已加载的插件")
        self.list = QListWidget()
        box.layout().addWidget(self.list, 1)
        lay.addWidget(box, 1)
        info = Card("如何安装扩展")
        note = info.add(QLabel("将可信的插件文件放入程序同级的 plugins 文件夹，重启后生效。插件会在本机执行代码，也可能访问题目等数据，请先核实来源。"))
        note.setObjectName("muted")
        note.setWordWrap(True)
        lay.addWidget(info)
        self.load_plugins(manager)

    def load_plugins(self, manager):
        self.list.clear()
        getter = getattr(manager, "loaded_plugins", None) or getattr(manager, "list_plugins", None)
        plugins = getter() if getter else []
        self.status.setText(f"已加载 {len(plugins)} 个")
        if not plugins:
            self.list.addItem("暂无已加载插件")
        for plugin in plugins:
            name = getattr(plugin, "name", None) or str(plugin)
            version = getattr(plugin, "version", "")
            item = QListWidgetItem(icon("plugins", "#087F70"), f"  {name}     {version}")
            item.setSizeHint(QSize(0, 52))
            self.list.addItem(item)
