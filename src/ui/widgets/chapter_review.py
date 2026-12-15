"""逐份核对章节测验与讨论。用户明确确认后，才返回编辑后的答案或回复。"""
from __future__ import annotations

from string import ascii_uppercase

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QDialog, QHBoxLayout, QLabel,
                               QPlainTextEdit, QRadioButton, QScrollArea, QVBoxLayout, QWidget)

from src.ui.widgets.common import Card, FlatButton, Toggle
from src.video.chapter_ai import normalize_reply


def _text(value, style=""):
    label = QLabel()
    label.setTextFormat(Qt.PlainText)
    label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    label.setWordWrap(True)
    label.setObjectName(style)
    label.setText(str(value or ""))
    return label


class ChapterReview(QDialog):
    def __init__(self, course, detail, action, parent=None, *, auto_submit=False):
        super().__init__(parent)
        quiz = detail["type"] == "quiz"
        title = "核对本份测验" if quiz else "核对讨论回复"
        self.setWindowTitle(title if action == "confirm" else "章节任务详情")
        self.resize(680, min(590 if quiz else 500, self.screen().availableGeometry().height() - 70))
        self.answers = {}
        self._questions = []
        self._reply = None
        questions = (detail.get("questions") or []) if quiz else []
        topic = (detail.get("topic") or "").strip()
        draft = (detail.get("text") or "").strip()
        ready = (bool(questions) and detail.get("total", len(questions)) == len(questions) if quiz else
                 detail["type"] == "discussion" and bool(topic and draft))
        editing = action == "confirm" and bool(detail.get("revision")) and ready
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(10)
        layout.addWidget(_text(course, "muted"))
        heading = "   ·   ".join(filter(None, (detail.get("chapter"), detail.get("title"))))
        layout.addWidget(_text(heading, "cardTitle"))
        if detail.get("reason"):
            layout.addWidget(_text(detail["reason"], "fieldLabel"))

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        content = QVBoxLayout(body)
        content.setContentsMargins(0, 0, 6, 0)
        for number, question in enumerate(questions, 1):
            content.addWidget(self._question(number, question, editing))
        if not quiz:
            if topic:
                subject = Card("讨论话题")
                subject.add(_text(topic))
                content.addWidget(subject)
            card = Card("回复内容")
            if editing:
                self._reply = QPlainTextEdit()
                self._reply.setAccessibleName("待发表的讨论回复")
                self._reply.setPlainText(draft)
                self._reply.setFixedHeight(116)
                self._reply.textChanged.connect(self._on_edit)
                card.add(self._reply)
            else:
                card.add(_text(draft or "暂无本地草稿。"))
            content.addWidget(card)
        elif not questions:
            card = Card("测验记录")
            card.add(_text("暂无本地草稿。"))
            content.addWidget(card)
        content.addStretch()
        scroll.setWidget(body)
        layout.addWidget(scroll, 1)
        self.consent = Toggle("我已核对本份测验的答案，确认在学习通正式交卷" if quiz else
                              "我已核对话题和回复内容，确认在学习通公开发表")
        self.consent.toggled.connect(self._validate)
        self.consent.setVisible(editing)
        layout.addWidget(self.consent)

        footer = QHBoxLayout()
        self.hint = _text("", "muted")
        footer.addWidget(self.hint, 1)
        close = FlatButton("取消" if action else "关闭")
        close.setAutoDefault(False)
        close.clicked.connect(self.reject)
        footer.addWidget(close)
        self.submit = FlatButton("", "primary")
        self.submit.setAutoDefault(False)
        self.submit.setVisible(bool(action))
        footer.addWidget(self.submit)
        layout.addLayout(footer)
        if action == "confirm":
            self.submit.setText("确认提交本卷" if quiz else "确认公开发表")
            self.submit.clicked.connect(self._confirm)
            if editing:
                self._validate()
            else:
                self.submit.setEnabled(False)
                self.hint.setText("草稿信息不完整，无法提交。")
        elif action == "verify":
            self.submit.setText("仅核实结果")
            self.hint.setText("仅查询学习通状态，绝不重复提交。")
            self.submit.clicked.connect(self.accept)
        elif action == "retry":
            if auto_submit:
                self.submit.setText("补答并交卷" if quiz else "重试并发表")
                self.hint.setText("补全后自动交卷，即使只剩一次机会或次数未知。" if quiz
                                  else "AI 将在本话题下公开发表回复。")
            else:
                self.submit.setText("补答并存草稿" if quiz else "生成回复草稿")
                self.hint.setText("草稿保存在本机，之后到「待确认」核对并提交。")
            self.submit.clicked.connect(self.accept)
        elif detail["state"] == "off":
            self.hint.setText("开启对应的 AI 功能后，再次连播即可处理。")
        elif detail["state"] in ("pending", "confirm"):
            self.hint.setText("请先在本课开启相应的 AI 功能。")

    def _question(self, number, question, editing):
        card = Card()
        kind = question.get("type") or ""
        stem = question.get("stem") or ""
        card.add(_text(f"{number}.  {kind}   {stem}", "fieldLabel"))
        options = question.get("options") or []
        answer = question.get("answer") or ""
        qid = question.get("id")
        multi = kind == "多选题"
        text = kind in ("简答题", "填空题")
        choice = (kind in ("多选题", "单选题", "判断题") and 2 <= len(options) <= 10
                  and all(options) and len(options) == len(set(options))
                  and (kind != "判断题" or len(options) == 2))
        if not editing or not (stem and qid and (text or choice)):
            self._questions.append((qid, kind, None))
            for letter, option in zip(ascii_uppercase, options):
                card.add(_text(f"{letter}.  {option}"))
            card.add(_text(f"本地答案   {answer or '待补答'}", "muted"))
            return card
        if text:
            if kind == "填空题":
                card.add(_text("多空之间用 | 分隔，按题目顺序填写。", "muted"))
            field = QPlainTextEdit()
            field.setAccessibleName(f"第 {number} 题答案")
            field.setPlainText(answer)
            field.setFixedHeight(98)
            field.textChanged.connect(self._on_edit)
            card.add(field)
            self._questions.append((qid, kind, field))
            return card
        group = QButtonGroup(card)
        group.setExclusive(not multi)
        self._questions.append((qid, kind, group))
        # 无法完整映射到当前选项的答案不自动勾选。
        if (not set(answer) <= set(ascii_uppercase[:len(options)])
                or answer != "".join(sorted(set(answer))) or (len(answer) > 1) != multi):
            answer = ""
        for index, option in enumerate(options):
            letter = ascii_uppercase[index]
            button = QCheckBox(letter) if multi else QRadioButton(letter)
            button.setAccessibleName(f"第 {number} 题 {letter} {option}")
            group.addButton(button, index)
            button.setChecked(letter in answer)
            row = QHBoxLayout()
            row.addWidget(button, 0, Qt.AlignTop)
            row.addWidget(_text(option), 1)
            card.layout().addLayout(row)
        group.buttonToggled.connect(self._on_edit)
        return card

    def _on_edit(self):
        self.consent.setChecked(False)
        self._validate()

    def _validate(self):
        if self._reply is not None:
            text = self._reply.toPlainText().strip()
            reply = normalize_reply(text)
            self.hint.setText(f"{len(text)} / 150 字，最多三句。" if reply else
                              "请写 1 至 3 句，最多 150 字，不含链接、@ 或标签。")
            self.consent.setEnabled(bool(reply))
            self.submit.setEnabled(bool(reply) and self.consent.isChecked())
            return {"text": reply} if reply else {}
        answers = {}
        for qid, kind, editor in self._questions:
            if editor is None:
                continue
            if isinstance(editor, QButtonGroup):
                value = "".join(ascii_uppercase[editor.id(btn)] for btn in editor.buttons() if btn.isChecked())
                if kind == "多选题" and len(value) < 2:
                    continue
            else:
                value = editor.toPlainText().strip()
                if kind == "填空题" and not all(v.strip() for v in value.split("|")):
                    continue
            if qid and value and len(value) <= 5000:
                answers[qid] = value
        complete = bool(answers) and len(answers) == len(self._questions)
        self.hint.setText(f"已作答 {len(answers)} / {len(self._questions)} 题" if complete
                          else "请补全答案。题型或题号无法识别时不可提交。")
        self.consent.setEnabled(complete)
        self.submit.setEnabled(complete and self.consent.isChecked())
        return answers

    def _confirm(self):
        answers = self._validate()
        if self.submit.isEnabled():
            self.answers = answers
            self.accept()
