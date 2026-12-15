"""章节测验的页面适配器。仅在当前任务卡内操作，是否可交卷由调度层决定。"""
from __future__ import annotations

import hashlib
import re
from time import monotonic
from urllib.parse import parse_qsl, urlsplit

from playwright.sync_api import Error, Locator

from src.config.semester import account_id
from src.core.fetcher import Question
from src.video.dom import GRADED_PATH, QUIZ_LABEL, READ_ATTACHMENT
from src.video.models import AccountChanged, NeedsUser, task_resource
from src.video.quiz_text import font_map


def _check_url(url, course):
    parts = urlsplit(url)
    host = parts.hostname or ""
    if (parts.scheme != "https" or not (host == "chaoxing.com" or host.endswith(".chaoxing.com"))
            or parts.username is not None or parts.password is not None):
        raise NeedsUser("页面不属于当前学习通课程。")
    for key, value in parse_qsl(parts.query):
        field = {"classid": "clazzid", "clazzid": "clazzid", "courseid": "course_id"}.get(key.lower())
        if field and course.get(field) and str(course[field]) != value:
            raise NeedsUser("页面课程或教学班已变更。")


class _TaskForm:
    """限定目标框架和教学班。只在收到可确认的响应后报告成功。"""
    kind = ""

    def __init__(self, web, chapter, item):
        self.web, self.chapter, self.item = web, chapter, item
        self.before_send = None
        self._sent = False
        self._id = ""
        self.timeout = min(5000, web.timeout)

    def _bind(self, root):
        self.root = root if isinstance(root, Locator) else root.locator("body")
        element = self.root.element_handle(timeout=self.timeout)
        self.frame = element.owner_frame()
        element.dispose()
        if not self.frame:
            raise NeedsUser("无法确定任务所属页面。")
        self._guard()

    def _guard(self):
        self.web.checkpoint()
        self.web.guard_task(self.chapter, self.item)
        if account_id(self.web.context) != self._uid:
            raise AccountChanged("章节页面登录账号发生变化。")
        frame = self.frame
        while frame:
            if frame.is_detached():
                raise NeedsUser("任务页面已切换，请重新核实。")
            if frame.url not in ("about:blank", "about:srcdoc") or not frame.parent_frame:
                _check_url(frame.url, self.web.course)
            frame = frame.parent_frame

    def _identity(self, ids, *, require_detail=False):
        observed = {task_resource(self.kind, v) for v in ids} - {""}
        if not observed and require_detail:
            raise NeedsUser("无法核实话题详情与入口是否一致。")
        keys = observed | ({self.item.resource, self._id} - {""})
        if len(keys) != 1:
            raise NeedsUser("未能唯一确定当前章节任务，请本人核实。")
        self._id = keys.pop()
        return self._id

    def _begin_send(self):
        if self._sent:
            raise NeedsUser("此项已经尝试发送，请先核实结果。")
        self._guard()
        if self.before_send:
            self.before_send()
        self._sent = True

    def _check_action(self, node):
        """不跟随操作按钮上的导航链接，显式表单地址也必须属于当前课程。"""
        href, action = node.evaluate("""node => [
            node.closest('a')?.getAttribute('href') || '',
            node.hasAttribute('formaction') ? node.formAction :
                (node.form?.hasAttribute('action') ? node.form.action : '')
        ]""")
        if href.strip() not in ('', '#') and not href.strip().lower().startswith('javascript:'):
            raise NeedsUser("操作将离开任务页面，请本人核实。")
        if action:
            _check_url(action, self.web.course)

    def __enter__(self):
        if self.item.kind != self.kind:
            raise NeedsUser("章节任务类型不匹配。")
        self._uid = account_id(self.web.context)
        if not self._uid:
            raise NeedsUser("无法核对当前学习通账号。")
        self._bind(self.web.task_root(self.chapter, self.item))
        return self

    def __exit__(self, *exc):
        pass


# 数据和输入元素使用同一套筛选规则，避免隐藏模板、选项乱序或同页多卷造成错填。
_READ = r"""(root, {target, font, mapping}) => {
    const rendered = n => n.getClientRects().length && getComputedStyle(n).visibility !== 'hidden'
        && !n.closest('[hidden],[inert]');
    const visible = n => rendered(n) && !n.closest('[aria-hidden=true]');
    // 新版测验的可见选项列表也带 aria-hidden。仅在题目内接收有角色的真实列表行。
    const visibleOption = n => visible(n) || (rendered(n) &&
        n.matches('.TiMu.newTiMu ul.Zy_ulTop[aria-hidden=true] > li:is([role=radio],[role=checkbox])')
        && !n.matches('[aria-hidden=true]') && !n.parentElement.parentElement.closest('[aria-hidden=true]'));
    const all = (n,s) => Array.from(n.querySelectorAll(s));
    const text = n => (n?.innerText || n?.value || '').trim();
    // 只转换实际使用测验字体的文本节点，保留同一行的题号、题型、原文和嵌套样式。
    // 不改写页面。在取点击目标时也要保证字形表和当前页面相同。
    let usesFont = false;
    const questionText = node => {
        if (!node) return '';
        let encoded = false;
        const parts = [];
        const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
        for (let n = walker.nextNode(); n; n = walker.nextNode()) {
            if (n.nodeType === Node.ELEMENT_NODE) {
                if (n.tagName === 'BR' && rendered(n)) parts.push(' ');
                continue;
            }
            const parent = n.parentElement;
            if (!rendered(parent)) continue;
            if (/\bfont-cxsecret\b/i.test(getComputedStyle(parent).fontFamily)) {
                encoded = usesFont = true;
                parts.push(Array.from(n.data, c => mapping?.[c] ?? c).join(''));
            } else parts.push(n.data);
        }
        return encoded ? parts.join('') : node.innerText || '';
    };
    const clean = s => s.replace(/\s+/g,' ').trim();
    const outer = nodes => nodes.filter(n => !nodes.some(p => p !== n && p.contains(n)));
    const selector = '.questionLi,.TiMu,.question-item,.questionItem,.work-question,[data-question-id],.mark_item';
    const blocks = outer(all(root,selector).filter(visible));
    const rows = blocks.map(block => {
        const hidden = block.querySelector('input[id^=answertype],input[name^=answertype]');
        const title = block.querySelector('.mark_name,.Zy_TItle,.Zy_Title,.question-title,.questionTitle,'+
            '.stem,.topic-title,[data-stem],h3,legend');
        const line = clean(questionText(title) || block.dataset.stem || '');
        const label = block.getAttribute('typename') || block.dataset.typeName || line.slice(0,25);
        const names = ['单选题','多选题','填空题','判断题','简答题'];
        const tag = names.findIndex(s => label.includes(s));
        const explicit = hidden?.value || block.dataset.typeCode || block.dataset.type || '';
        const code = /^[0-9]+$/.test(explicit) ? explicit : (tag >= 0 ? String(tag) : '');
        // newTiMu 的 data 是题型，同一份卷会重复。用该题的答题控件编号并核对所有选项。
        const modern = block.matches('.TiMu.newTiMu');
        const hiddenId = (hidden?.id || hidden?.name || '').match(/^answertype_?([\w-]+)$/)?.[1];
        const candidates = new Set([block.dataset.questionId,hiddenId,
            ...all(block,'li[qid]').map(li=>li.getAttribute('qid'))].filter(Boolean));
        const id = modern ? [...candidates][0] || '' : block.dataset.questionId || block.getAttribute('data') ||
            block.id.match(/^(?:question|ques|TiMu)_?([\w-]+)$/i)?.[1] ||
            hiddenId || '';
        const stem = line.replace(/^\s*\d+\s*[.、．]?\s*(?=[\[【(（])/,'')
            .replace(/^\s*[\[【(（]\s*(?:单选题|多选题|填空题|判断题|简答题)\s*[\]】)）]\s*/,'');
        const fields = all(block,'input[type=text],input:not([type]),textarea,[contenteditable=true]')
            .filter(visible);
        const inputs = all(block,'input[type=radio],input[type=checkbox]');
        const options = outer(all(block,'.pc-QuesAnswerLst-listItem,.Zy_ulTop > li,.Zy_ulTm > li,.num_option,'+
            '.answerList > li,.answer-list > li,li.option,li.choice,.choice,.option,[data-option],'+
            '[role=radio],[role=checkbox],label').filter(n => visibleOption(n) &&
                (n.tagName !== 'LABEL' || n.querySelector('input[type=radio],input[type=checkbox]') ||
                    n.control?.matches('input[type=radio],input[type=checkbox]'))));
        if (!options.length) {
            for (const input of inputs) {
                const option = input.closest('li,label') || input;
                if (visibleOption(option)) options.push(option);
            }
        }
        const chosen = [], controls = [];
        const labels = options.map((opt,i) => {
            const input = opt.matches('input') ? opt :
                opt.querySelector('input[type=radio],input[type=checkbox]') || opt.control;
            const checked = '.checked,.selected,.active,.current,.on,.check_answer,.check_answer_dx,' +
                '.check_answer_true,.check_answer_false,[aria-checked=true],[aria-selected=true]';
            if (input ? input.checked : (opt.matches(checked) || opt.querySelector(checked)))
                chosen.push(String.fromCharCode(65+i));
            controls.push(input && visible(input) ? input : opt);
            const body = opt.matches('.Zy_ulTop > li') && opt.querySelector(':scope > .after');
            if (body && rendered(body)) return clean(questionText(body));
            const raw = clean(questionText(opt) || opt.getAttribute('aria-label') || '');
            return raw.replace(/^[A-Z]\s*[.、．:：\s]\s*/,'');
        });
        // 同步核对学习通为本题保存的选项，遇到未知值或与可见选中状态冲突时停止回填。
        if (id && modern && ['0','1','3'].includes(code)) {
            const fields = all(block,'input[type=hidden]').filter(n=>n.name==='answer'+id);
            if (fields.length===1 && fields[0].value.trim()) {
                const stored = fields[0].value.toUpperCase().replace(/[\s,]/g,'');
                let letters = [...new Set(stored)].sort().join('');
                if (code==='3' && /^(TRUE|FALSE)$/.test(stored)) {
                    const pattern = stored==='TRUE' ? /^(对|正确|是|√|✓|true)$/i : /^(错|错误|否|×|✗|false)$/i;
                    const index = labels.findIndex(s=>pattern.test(s));
                    letters = index < 0 ? '' : String.fromCharCode(65+index);
                }
                if (!/^[A-J]+$/.test(letters) || [...letters].some(c=>c.charCodeAt(0)-65>=labels.length)
                        || (chosen.length && chosen.join('')!==letters)) chosen.push('?');
                else if (!chosen.length) chosen.push(...letters);
            }
        }
        const values = fields.map(n => (n.isContentEditable ? n.innerText : n.value).trim());
        const images = all(block,'img,canvas,svg,math').map(n =>
            n.getAttribute('data-original') || n.getAttribute('data-src') || n.currentSrc || n.src || n.outerHTML);
        const matched = (!modern || candidates.size === 1) && (tag < 0 || String(tag) === code);
        return {id,code: matched ? code : '',stem,options:labels,
            name:matched ? names[code] || '' : '',images,fields:values,chosen:chosen.join(''),controls,editors:fields};
    });
    if (usesFont) {
        const faces = new Set();
        for (const style of document.querySelectorAll('style')) {
            for (const [rule] of style.textContent.matchAll(/@font-face\s*\{[^}]*\}/gi)) {
                if (!/\bfont-cxsecret\b/i.test(rule)) continue;
                const data = rule.match(/;base64,\s*([a-z0-9+/=\s]+)/i)?.[1];
                if (data && data.length <= 3000000) faces.add(data.replace(/\s/g,''));
            }
        }
        const current = faces.size === 1 ? [...faces][0] : '';
        if (!current || current !== font) return target ? null : {font:current};
    }
    if (target) {
        const row = rows[target.index];
        if (!row || row.stem !== target.stem || row.id !== target.id ||
            row.code !== target.code || JSON.stringify(row.options) !== JSON.stringify(target.options) ||
            row.chosen !== target.chosen || JSON.stringify(row.fields)!==JSON.stringify(target.fields))
            return null;
        return (target.choice ? row.controls : row.editors)[target.slot] || null;
    }
    const modal = '#workpop,[role=dialog],[role=alertdialog],dialog[open],.dialog,.ans-modal,.layui-layer,.popDiv,.alertWindow,'+
        '#confirmSubWin,#submitBack,#verifyCodeWin,#verifyCodeTipWin,#audioLimitTimesWin,.AlertCon02';
    const outside = s => all(root,s).filter(el => visible(el) && !el.closest(
        selector+',.answer-list,[contenteditable=true],.comment-list,.reply-list,'+modal));
    const labels = outside('span,p,div,li,em,strong,h1,h2,h3,b,dt,dd,a,button,input[type=submit],[role=status],[data-status]')
        .filter(n => n.childElementCount <= 4 && !n.querySelector(selector+','+modal))
        .map(n=>text(n).replace(/\s+/g,'')).filter(t => t && t.length<=180);
    const params = Array.from(new URL(location.href).searchParams.entries());
    const ids = params.filter(([k])=>/^(?:work|quiz)id$/i.test(k)).map(([,v])=>v);
    const attempts = [];
    for (const el of [root,...all(root,'[data-quiz-id],[data-work-id],input[type=hidden],[data-attempt-id]')]) {
        if (el.closest(selector)) continue;
        ids.push(el.dataset.quizId,el.dataset.workId);
        if (/^(?:work|quiz)id$/i.test(el.name || el.id)) ids.push(el.value);
        attempts.push(el.dataset.attemptId);
        if (/^(?:attemptid|workanswerid|answerid)$/i.test(el.name || el.id)) attempts.push(el.value);
    }
    const attr = name => [root,...outside('['+name+']')].map(n=>n.getAttribute(name)).filter(Boolean);
    return {rows:rows.map(({controls,editors,...row})=>row),labels,
        chapter:root.matches('.ans-quiz,[data-quiz-id]') || !!outside('.ans-quiz,[data-quiz-id]').length ||
            labels.some(s=>/__QUIZ_LABEL__/.test(s)),
        ids:ids.filter(Boolean),attempts:attempts.filter(Boolean),
        remaining:attr('data-remaining-attempts'),total:attr('data-question-count'),
        status:attr('data-quiz-status'),busy:outside('[aria-busy=true],.loading').length>0};
}""".replace("__QUIZ_LABEL__", QUIZ_LABEL)


def _single_number(labels, pattern, attributes, *, unlimited=False):
    values = {int(n) for n in attributes if n.isascii() and n.isdigit() and len(n) <= 6}
    if unlimited:
        values.add(-1)
    for line in labels:
        values.update(int(n) for n in re.findall(pattern, line))
    return values.pop() if len(values) == 1 else None


def _metadata(raw):
    labels = raw['labels']
    status = set(labels + raw['status'])
    if any(re.fullmatch(r"(?:本次)?(?:考试|作业|期末考试|单元考试|提交作业|提交试卷|考试须知)", s) for s in status):
        raise NeedsUser("检测到作业或考试页面，已停止章节测验操作。")
    remaining = _single_number(
        labels, r"(?:剩余(?:可)?(?:提交|答题)(?:次数)?[：:]?|还可提交)(\d+)(?=次|$)", raw['remaining'],
        unlimited=bool(status.intersection({"提交次数不限", "不限提交次数", "可无限次提交", "答题次数不限"})))
    total = _single_number(labels, r"(?:题量|总题数)[：:]?(\d+)(?=道?题|满分|$)", raw['total'])
    if not raw['total'] and not any('题量' in s or '总题数' in s for s in labels):
        total = _single_number(labels, r"^共计?(\d+)道?题", [])
    flags = {
        'passed': {'passed', '任务点已完成', '已达标', '已通过'},
        'graded': {'graded', '已批阅', '已批改', '已评分', '已提交已批阅'},
        'submitted': {'submitted', '已提交', '待批阅', '待批改', '已交卷', '已交', '提交成功',
                      '已提交待批阅', '已提交，待批阅', '已提交待批改', '已提交，待批改'},
        'closed': {'closed', '已截止', '已结束', '只读', '未开放', '已过期'},
    }
    for state, values in flags.items():
        if status.intersection(values):
            return state, remaining, total
    if remaining == 0:
        return 'closed', remaining, total
    return ('open' if raw['rows'] and not raw['busy'] else 'unknown'), remaining, total


def _snapshot_question(row):
    qid = row['id']
    if not qid:
        qid = 'stem-' + hashlib.sha256(row['stem'].encode()).hexdigest()[:24]
    return Question(qid=qid, type_name=row['name'], type_code=row['code'],
                    stem=row['stem'], options=row['options'],
                    images=['image-' + hashlib.sha256(v.encode()).hexdigest() for v in row['images']])


def _answers(rows, questions):
    existing = {}
    for row, question in zip(rows, questions):
        answer = row['chosen']
        if any(row['fields']):
            answer = '|'.join(row['fields'])
        if answer:
            existing[question.id] = answer
    return existing


def _validate(row, answer):
    if not answer or not answer.strip() or row['images'] or not row['stem']:
        raise NeedsUser("测验答案不完整，保留已有答案。")
    if row['code'] in ('0', '1', '3'):
        if (not re.fullmatch('[A-Z]+', answer) or answer != ''.join(sorted(set(answer))) or
                len(row['options']) < 2 or any(not v for v in row['options']) or
                any(ord(v)-65 >= len(row['options']) for v in answer) or
                (row['code'] == '1') != (len(answer) > 1)):
            raise NeedsUser("答案与题目选项不匹配。")
        return True, [(ord(v)-65, None) for v in answer]
    if row['code'] in ('2', '4'):
        parts = [v.strip() for v in answer.split('|')] if row['code'] == '2' else [answer]
        if len(parts) == len(row['fields']) and all(parts):
            return False, list(enumerate(parts))
    raise NeedsUser("题型或输入框无法可靠识别。")


class ChapterQuiz(_TaskForm):
    kind = "quiz"
    _BLOCKED = '#verifyCodeWin,#verifyCodeTipWin,#audioLimitTimesWin'
    _MODALS = (_BLOCKED + ',#workpop,#confirmSubWin,#submitBack,.AlertCon02,'
               '[role=dialog],[role=alertdialog],dialog[open],.layui-layer,.popDiv,.alertWindow,.ans-modal,.dialog')

    def __init__(self, web, chapter, item):
        super().__init__(web, chapter, item)
        self._original = self._expected = None
        self._font = {}
        self.confirmed_last_attempt = False

    def _review_snapshot(self):
        # 阅卷页不会再交卷。跳过试题、字形和答案读取，防止将已批阅的题目当成新作答区。
        review = self.frame.evaluate(READ_ATTACHMENT)
        attempt = review['reviewAttempt']
        if (not review['review'] or review['veto'] or not review['verifiedId'] or not attempt
                or not self.web.is_chapter_quiz(self.chapter, self.item, self.frame)):
            raise NeedsUser("未能核实本卷的批阅结果。")
        ident = self._identity(review['workIds'], require_detail=True)
        if self._original and self._original[1] and self._original[1] != attempt:
            raise NeedsUser("批阅页与本次作答轮次不一致。")
        state = 'passed' if self.item.passed is True else 'graded'
        return dict(id=ident, attempt=attempt, status=state, verified_open=False, review=True,
                    questions=[], total=None, remaining=None, existing={}), []

    def _snapshot(self):
        self._guard()
        frame = self.frame
        chapter = shared_work = False
        while frame:
            path = urlsplit(frame.url).path.lower()
            if re.search(r'/(?:exam|homework|assignment)', path):
                raise NeedsUser("当前页面不属于章节测验。")
            shared_work |= bool(re.search(r'/work/(?:do|view)homework', path))
            chapter |= '/ananas/modules/work/' in path
            frame = frame.parent_frame
        if urlsplit(self.frame.url).path.lower().endswith(GRADED_PATH):
            return self._review_snapshot()
        if self.item.review:
            raise NeedsUser("批阅页已切换，请重新核实。")
        raw = self.root.evaluate(_READ, self._font, timeout=self.timeout)
        if 'font' in raw:
            self._font = dict(font=raw['font'], mapping=font_map(raw['font']))
            raw = self.root.evaluate(_READ, self._font, timeout=self.timeout)
        if 'font' in raw or any('\ufffd' in s for row in raw['rows'] for s in (row['stem'], *row['options'])):
            raise NeedsUser("测验字形不完整或页面已变化，请重新读取题目。")
        state, remaining, total = _metadata(raw)
        if shared_work or (state == 'open' and not (chapter or raw['chapter'])):
            if not self.web.is_chapter_quiz(self.chapter, self.item, self.frame):
                raise NeedsUser("未能核实这份试卷属于选中的章节测验。")
        ident = self._identity(raw['ids'])
        observed_id = any(task_resource(self.kind, value) == ident for value in raw['ids'])
        if self._sent and not observed_id and state in ('submitted', 'graded', 'passed'):
            # 点击后页面可能导航到通用提示或别的任务，不能用点击前缓存的卷号认领回执。
            state = 'unknown'
        attempts = set(raw['attempts']) - {'0', '-1'}
        if len(attempts) > 1:
            raise NeedsUser("测验作答轮次不明确。")
        rows = raw['rows']
        questions = [_snapshot_question(r) for r in rows]
        if len({q.id for q in questions}) != len(rows):
            raise NeedsUser("题号或题干重复，无法可靠定位题目。")
        current = dict(id=ident, attempt=attempts.pop() if attempts else '',
                       questions=questions, total=total, remaining=remaining,
                       status=state, existing=_answers(rows, questions))
        # 有题目不代表尚未交卷，复查时还需明确的待办状态、完整试卷和当前卷号。
        labels = set(raw['labels'] + raw['status'])
        current['verified_open'] = bool(
            not self._sent and state == 'open' and total == len(rows) and observed_id
            and labels.intersection({'待完成', '未提交', '未作答', '待提交', '未交卷', 'unsubmitted'})
            and not any(re.search(r'重做|重答|重新(?:提交|答题|作答)|再次提交|已提交[1-9]', s) for s in labels))
        return current, rows

    def read(self):
        data, _ = self._snapshot()
        if data['verified_open']:
            button = self._submission_button()
            data['verified_open'] = button is not None and not self._dialogs()
            if data['verified_open']:
                try:
                    self._check_action(button)
                except NeedsUser:
                    data['verified_open'] = False
        if data["status"] == "open" and not self._expected:
            self._original = self._signature(data)
            self._existing = data['existing'].copy()
        return data

    @staticmethod
    def _signature(data):
        return (data['id'], data['attempt'], data['total'], data['remaining'],
                [q.to_dict() for q in data['questions']])

    def _verify(self, expected):
        data, rows = self._snapshot()
        if (data['status'] != 'open' or self._signature(data) != self._original
                or data['existing'] != expected):
            raise NeedsUser("测验内容、提交机会或页面答案已变化，请重新核实。")
        return data, rows

    def fill(self, answers):
        if not self._original or self._sent:
            raise NeedsUser("请重新核对测验。")
        data, rows = self._verify(self._existing)
        if (data["total"] != len(rows) or not rows or set(answers) != {q.id for q in data['questions']} or
                any(answers.get(k) != v for k, v in self._existing.items())):
            raise NeedsUser("题量、答案或已有草稿不匹配，未覆盖原答案。")
        writes = []
        for i, (row, question) in enumerate(zip(rows, data['questions'])):
            choice, fields = _validate(row, answers[question.id])
            if question.id not in self._existing:
                for slot, value in fields:
                    target = {k: row[k] for k in ('id', 'stem', 'options', 'code')}
                    writes.append((dict(target, index=i, choice=choice, slot=slot,
                                        fields=list(row['fields']), chosen=row['chosen']), value))
                    if choice:
                        row['chosen'] += chr(65 + slot)
                    else:
                        row['fields'][slot] = value
        for target, value in writes:
            self._guard()
            handle = self.root.evaluate_handle(_READ, dict(self._font, target=target), timeout=self.timeout)
            try:
                node = handle.as_element()
                if not node or not node.is_enabled():
                    raise NeedsUser("选项或输入框已变化，请重新核实。")
                if target['choice']:
                    node.click(timeout=self.timeout)
                else:
                    node.fill(value, timeout=self.timeout)
            finally:
                handle.dispose()
        self._verify(answers)
        self._expected = dict(answers)

    def _submission_button(self):
        button = self.root.locator(
            "button:visible,a:visible,[role=button]:visible"
        ).filter(has_text=re.compile(r"^\s*(?:提交|提交答案|提交测验|确认交卷|交卷)\s*$")).or_(
            self.root.locator('input:is([type=submit],[type=button]):is([value="提交"],[value="提交测验"]):visible'))
        if button.count() != 1 or not button.is_enabled() or button.evaluate(
                """(b,modal) => !!b.closest('.questionLi,.TiMu,.question-item,.questionItem,[data-question-id],'
                    + '.mark_item,.work-question,.ans-videoquiz,[aria-disabled=true],.disabled,[inert],'+modal)""",
                self._MODALS):
            return None
        return button

    def _dialogs(self):
        """只检查当前题页及其祖先，避免点击相邻测验或其他标签页的弹窗。"""
        dialogs, frame = [], self.frame
        while frame:
            candidates = frame.locator(f':is({self._MODALS}):visible')
            indexes = candidates.evaluate_all("""boxes => boxes.flatMap((b, i) => {
                if (b.closest('[hidden],[inert],.questionLi,.TiMu,.ans-videoquiz') ||
                    boxes.some(other => other !== b && other.contains(b))) return [];
                return [i];
            })""")
            dialogs.extend((frame, candidates.nth(i)) for i in indexes)
            frame = frame.parent_frame
        return dialogs

    def _allow_prompt(self, body):
        body = re.sub(r'\s+', '', body)
        if not body or len(body) > 320 or re.search(
                r'未(?:答|作答|填写|完成|选择|做)|漏答|还(?:有|剩).+?题|重新|重做|作业|考试|验证|登录|'
                r'删除|退出|返回|退回|撤回|撤销|取消提交|重复提交|再次提交|放弃|中止|失败|错误|不可提交|无法提交', body):
            return False
        if not self.confirmed_last_attempt and re.search(r'最后[一1]次|(?:仅剩|还剩|只剩)[一1]次', body):
            return False
        return bool(re.search(r'(?:确认|确定|是否)(?:要|现在)?(?:提交|交卷)|(?:提交|交卷)(?:吗|么)[？?]', body))

    def _confirm_modal(self, frame, modal, name):
        # 提示正文必须明确询问交卷。按钮名、隐藏模板及任意页面上的「确定」不能作为依据。
        self._verify(self._expected)
        info = modal.evaluate(r"""(m,blocked) => {
            if (m.matches(blocked) || m.querySelector(blocked) ||
                (m.matches('.AlertCon02') && !m.matches('#confirmSubWin,#submitBack'))) return null;
            const walker = document.createTreeWalker(m,NodeFilter.SHOW_TEXT);
            let body = '';
            while (walker.nextNode()) {
                const p = walker.currentNode.parentElement;
                if (p.getClientRects().length && getComputedStyle(p).visibility !== 'hidden' &&
                    !p.closest('button,a,input,[role=button],#popok,[hidden],script,style'))
                    body += walker.currentNode.nodeValue;
            }
            const ids = [m,...m.querySelectorAll('[data-work-id],[data-quiz-id],input[type=hidden]')]
                .flatMap(el => [el.dataset.workId,el.dataset.quizId,
                    /^(work|quiz)id$/i.test(el.name || el.id) && el.value]).filter(Boolean);
            return {body, ids, name:m.id};
        }""", self._BLOCKED, timeout=self.timeout)
        if (not info or info['name'] != name or not self._allow_prompt(info['body'])
                or any(task_resource('quiz', value) != self._id for value in info['ids'])):
            return False
        if name in ('confirmSubWin', 'submitBack'):
            if frame != self.frame or modal.locator('#tipContent:visible').count() != 1:
                return False
            tip = modal.locator('#tipContent:visible').inner_text(timeout=self.timeout)
            if not self._allow_prompt(tip):
                return False
        ok = modal.locator('button:visible,a:visible,[role=button]:visible,#popok:visible').filter(
            has_text=re.compile(r'^\s*(?:确认|确定|确认提交|确定提交|提交|确认交卷|确定交卷|交卷)\s*$')).or_(
            modal.locator('input:is([type=submit],[type=button]):visible:is([value=确认],[value=确定],'
                          '[value=确认提交],[value=确定提交],[value=提交])'))
        if ok.count() != 1 or not ok.is_enabled() or not ok.evaluate("""(b,name) => {
            if (b.matches('#popno,#nextFocusButton,#submitBackCancel,.disabled,[aria-disabled=true]')) return false;
            if (name === 'confirmSubWin') return b.matches('a.bluebtn[onclick*="submitCheckTimes"]');
            if (name === 'submitBack') return b.matches('#submitBackOk.bluebtn');
            return true;
        }""", name, timeout=self.timeout):
            return False
        handle = ok.element_handle(timeout=self.timeout)
        try:
            self._check_action(handle)
            if not handle.is_visible() or not handle.is_enabled():
                return False
            handle.click(timeout=self.timeout)
            return True
        finally:
            handle.dispose()

    def submit(self):
        if self._sent:
            raise NeedsUser("此项已经尝试发送，请先核实结果。")
        if not self._expected:
            raise NeedsUser("尚未确认整份测验的回填结果。")
        data, _ = self._verify(self._expected)
        if data['remaining'] in (None, 1) and not self.confirmed_last_attempt:
            raise NeedsUser("请先确认最后一次提交或次数未知的测验。")
        if self._dialogs():
            raise NeedsUser("已有弹窗，请先核对页面再提交。")
        button = self._submission_button()
        if button is None:
            raise NeedsUser("未能唯一确定本测验的提交按钮。")
        submit = button.element_handle(timeout=self.timeout)
        page = self.frame.page
        confirmed, rejected = "", False

        def native(dialog):
            nonlocal confirmed, rejected
            if not confirmed and not rejected and dialog.type == "confirm" and self._allow_prompt(dialog.message):
                confirmed = 'native'
                dialog.accept()
            else:
                rejected = True
                dialog.dismiss()

        try:
            self._check_action(submit)
            self._begin_send()
            self._verify(self._expected)
            self._check_action(submit)
            current_button = self._submission_button()
            if (current_button is None or not current_button.evaluate("(b, prior) => b === prior", submit)
                    or self._dialogs()):
                return 'unknown'
            # 只处理本次点击同步触发的原生确认框，避免监听后续题目或同页其他任务。
            page.on("dialog", native)
            try:
                submit.click(timeout=self.timeout)
            finally:
                page.remove_listener("dialog", native)
            end = monotonic() + self.timeout / 1000
            while monotonic() < end:
                try:
                    current, _ = self._snapshot()
                except (Error, NeedsUser):
                    # 提交后页面可能已切换到批阅页，但标题或作答编号还没加载。
                    # 在原超时内仅读取回执，不重复点击提交或确认按钮。
                    if self.frame.is_detached() or not urlsplit(self.frame.url).path.lower().endswith(GRADED_PATH):
                        raise
                    page.wait_for_timeout(120)
                    continue
                if current['status'] in ('submitted', 'graded', 'passed'):
                    return current['status']
                if rejected:
                    return 'unknown'
                # 部分版本点击「确定」后会先校验次数，再弹出另一种提交确认框。
                # 同一个确认框即使仍然可见，也不重复点击。
                if confirmed in ('', 'confirmSubWin'):
                    dialogs = self._dialogs()
                    if dialogs:
                        if len(dialogs) != 1:
                            return 'unknown'
                        frame, modal = dialogs[0]
                        name = modal.get_attribute("id", timeout=self.timeout) or ""
                        if not confirmed or name in ("workpop", "submitBack"):
                            if not self._confirm_modal(frame, modal, name):
                                return 'unknown'
                            confirmed = name or 'dialog'
                            end = monotonic() + self.timeout / 1000
                page.wait_for_timeout(120)
        except (Error, NeedsUser):
            if not self._sent:
                raise
            return 'unknown'
        finally:
            submit.dispose()
        return 'unknown'
