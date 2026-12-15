"""章节讨论。仅提取置顶主帖，逐页核对本人回复，禁止在楼层下跟帖。"""
from __future__ import annotations

from contextlib import suppress
from time import monotonic
from urllib.parse import urlsplit

from playwright.sync_api import Error

from src.video.bbs import bbs_resource
from src.video.chapter_quiz import _TaskForm, _check_url
from src.video.models import NeedsUser


_DETAIL = r"""(root, {uid, target, bbs, expectedTitle, verified}) => {
    const visible = n => n.getClientRects().length && getComputedStyle(n).visibility !== 'hidden'
        && !n.closest('[hidden],[inert],[aria-hidden=true]');
    const all = (n,s) => [...n.querySelectorAll(s)].filter(visible);
    const text = n => (n?.innerText || '').trim();
    const one = nodes => nodes.length === 1 ? nodes[0] : null;
    const row = bbs ? '.topicDetail_replyItem' :
        '[data-reply-id],[data-replyid],.reply-item,.replyItem,.reply-list > li,'+
        '.replyList > li,.comment-list > li,.comment-item,.topic-reply-item,.floor-item';
    const outside = s => all(root,s).filter(el=>!el.closest(row+',.reply-list,.replyList,.comment-list'));
    let title = null;
    if (bbs) {
        const box = one(outside('#bbsTopicDetail .topicDetail_title'));
        const tags = box ? all(box,':scope > span') : [];
        if (tags.length > 1 && one(tags.slice(1).filter(n=>n.matches('.tag.blue') && text(n)==='置顶')))
            title = tags[0];
    } else {
        const candidates = outside('.topic-title,.topicTitle,.topic_tit,.topic-title-text,.topic-detail-title,'+
            '[data-topic-title],h1,h2,h3');
        const titles = candidates.filter(n => !candidates.some(other=>other!==n && n.contains(other)));
        title = one(titles.filter(n => n.closest('[data-pinned="true"],[data-pinned="1"]') ||
            [n,...all(n.parentElement,'span,em,i,b,.pinned,.stick')].some(el =>
                !el.closest(row) && text(el)==='置顶')));
    }
    const topic = bbs ? text(title).replace(/\s+/g,' ') :
        text(title).replace(/^\s*置顶\s*|\s*置顶\s*$/g,'').trim();
    if (bbs && target && (!topic || topic !== expectedTitle)) return null;
    const ids = bbs ? [] : [...new URL(location.href).searchParams.entries()].filter(([k])=>
        /^(?:topic|discuss|discussion)id$/i.test(k) ||
        (/^(?:topic|discuss)(?:detail)?$/i.test(location.pathname.split('/').pop()) && k==='id')
    ).map(([,v])=>v);
    if (!bbs) for (const el of [root,...root.querySelectorAll('[data-topic-id],[data-topicid],[data-discuss-id],'+
            '[data-discussid],input[type=hidden]')]) {
        if (el.closest(row)) continue;
        ids.push(el.dataset.topicId,el.dataset.topicid,el.dataset.discussId,el.dataset.discussid);
        if (/^(?:topic|discuss|discussion)id$/i.test(el.name || el.id)) ids.push(el.value);
    }
    const rows = all(root,bbs ? '.topicDetail_replyList > .topicDetail_replyItem' : row)
        .filter(n=>!n.parentElement?.closest(row));
    let mine = false, complete = true;
    const seen = new Set();
    const floors = [];
    for (const r of rows) {
        if (bbs) {
            // 只认顶层楼层作者的头像路径。realid 是另一套编号，楼中楼的回复也不算。
            const avatar = one(all(r,':scope > .topicDetail_info img.topicDetail_avatar')
                .filter(n=>n.closest(row)===r));
            const person = avatar?.src.match(/^https:\/\/photo\.chaoxing\.com\/p\/([1-9]\d+)_/i)?.[1];
            const id = r.id.toLowerCase().replaceAll('-','');
            if (!/^(?:[a-f\d]{32}|[a-f\d]{8}-(?:[a-f\d]{4}-){3}[a-f\d]{12})$/i.test(r.id)
                    || seen.has(id) || !person)
                complete = false;
            else {
                if (person === uid) mine = true;
                const label = one(all(r,'.topicReply_right .otherInfo .floor')
                    .filter(n=>n.closest(row)===r));
                const floor = Number(text(label).match(/^第\s*(\d+)\s*楼$/)?.[1]);
                if (floor === rows.length - floors.length)
                    floors.push([floor,id,person]);
            }
            seen.add(id);
            continue;
        }
        const people = [r,...all(r,'.author,.user,.avatar,[data-author-id],.user-name,.username,'+
            '.head, .reply-author, .author img, img.avatar')].filter(n=>n.closest(row)===r);
        const keys = new Set();
        for (const p of people) {
            const person = p.dataset.authorId || p.dataset.uid || p.dataset.userId || p.dataset.userid ||
                p.getAttribute('uid') || p.getAttribute('userid') ||
                p.src?.match(/^https:\/\/photo\.chaoxing\.com\/p\/(\d+)(?:_|\.|$)/i)?.[1];
            if (/^[1-9]\d*$/.test(person)) keys.add(person);
        }
        if (r.dataset.mine==='true' || (keys.size===1 && keys.has(uid))) mine = true;
        if (keys.size!==1) complete = false;
    }
    const labels = outside('span,p,div,em,strong,h4,[role=status]').filter(n =>
        !n.contains(title) && !n.querySelector(row+',textarea,[contenteditable=true]') && n.childElementCount<5
    ).map(n => text(n).replace(/\s+/g,'')).filter(s=>s.length<60);
    const totals = new Set();
    for (const value of [root,...outside('[data-reply-count]')].map(n=>n.dataset.replyCount))
        if (/^\d+$/.test(value)) totals.add(Number(value));
    for (const s of labels) {
        const count = s.match(/^(?:共)?(\d+)条回复/);
        if (count) totals.add(Number(count[1]));
        if (/^(?:暂无回复|还没有回复|暂无人回复)$/.test(s)) totals.add(0);
    }
    const more = all(root,bbs ? '.loadMore .loadText' : 'a,button,[role=button],.loadMore,.load-more,span,div').filter(n =>
        !n.closest(row) && /^(?:点击)?加载更多(?:回复)?(?:[≫>》»]+)?$/.test(text(n).replace(/\s+/g,'')));
    const load = one(more.filter(n=>!more.some(el=>el!==n && n.contains(el))));
    const editor = one(outside(bbs ? '.replyEdit .textareawrap textarea[placeholder="回复话题"]' :
            'textarea,[contenteditable=true]').filter(n=>
        !n.matches('[disabled],[readonly],[aria-disabled=true]') &&
        (n.getAttribute('placeholder') || n.dataset.placeholder || n.getAttribute('aria-label'))==='回复话题'));
    let button = null;
    if (editor && bbs) {
        const box = editor.closest('.replyEdit');
        button = one(all(box,'.replyEditBtnGroup div.addReply').filter(n=>
            n.closest('.replyEdit') === box && !n.closest(row) && text(n)==='回复' &&
            !n.matches('.disabled,[disabled],[aria-disabled=true]')));
    } else if (editor) {
        for (let box=editor.parentElement; box && root.contains(box); box=box.parentElement) {
            if (box.contains(title) || box.querySelector(row)) break;
            const actions = all(box, 'button,a,[role=button],input[type=button],input[type=submit]')
                .filter(n=>/^(?:回复|回复话题|发表回复)$/.test(text(n) || n.value) &&
                    !n.matches('[disabled],[aria-disabled=true]'));
            if (actions.length) { button=one(actions);break; }
        }
    }
    let total = one([...totals]);
    let busy = outside('[aria-busy=true],.loading').length > 0;
    let evidence = '', singleList = true;
    if (bbs) {
        const count = one(outside('.topicDetail_replyTitle .classReplyCount'));
        const amount = text(count).replace(/\s+/g,'').match(/^(?:共)?(\d+)(?:条回复)?$/);
        total = amount ? Number(amount[1]) : null;
        singleList = outside('.topicDetail_replyList').length === 1;
        if (total === null || more.length > 1 || !singleList) complete = false;
        // 第一次翻页后容器一直带 loading。由可见的“加载更多”或末页文案判断就绪。
        busy = outside('[aria-busy=true],.loading').some(n=>
            !n.matches('.loadMore') || n.matches('[aria-busy=true]') ||
            (text(n)!=='已经到底了' && !(load && n.contains(load) && !all(n,'.loadingText').length)));
        // 部分班级的统计比实际楼层少一条。只有明确到底、楼层从 N 连续到 1，
        // 且两次分页结果逐条相同才接受。仅在当前页面内存里比对，不提供给模型。
        const end = one(outside('.loadMore'));
        if (complete && !mine && total > 0 && rows.length === total + 1 &&
                floors.length === rows.length && !busy && !more.length && text(end)==='已经到底了')
            evidence = JSON.stringify(floors);
    }
    const closed = labels.some(s=>/^(?:讨论已截止|话题已关闭|已结束|已截止|禁止回复|已关闭回复)$/.test(s));
    // 新回复先出现、计数后刷新时，本人顶层楼层已经足以阻止再次发表。
    const replied = bbs ? mine && singleList && seen.size===rows.length : mine || labels.includes('本人已回复');
    const accounted = total===rows.length || (evidence && evidence===verified);
    const status = replied ? 'replied' : closed ? 'closed' :
        (!load && accounted && complete && editor && !busy)
        ? 'open' : 'unknown';
    if (target==='load') return load;
    if (bbs && target && status!=='open') return null;
    if (target==='editor') return editor;
    if (target==='button') return button;
    return {topic, ids:ids.filter(Boolean), status: topic ? status : 'unknown', count:rows.length, detail:!!editor,
        total, more:!!load, busy, complete, evidence,
        draft:(editor?.isContentEditable ? editor.innerText : editor?.value) || ''};
}"""


class Discussion(_TaskForm):
    kind = 'discussion'

    def __enter__(self):
        super().__enter__()
        self._popup = None
        self._initial = self.web.page.url
        self._detail_url = None
        self._topic = ""
        self._verified = ""
        try:
            if self.item.bbs:
                self._open()
            else:
                info = self._probe()
                if not info['topic'] and not info['detail']:
                    self._open()
            return self
        except BaseException:
            self.__exit__()
            raise

    def __exit__(self, *exc):
        with suppress(Error):
            if self._popup and not self._popup.is_closed():
                self._popup.close()
        page = self.web.page
        if not page.is_closed() and page.url != self._initial:
            self.web.current, self.web.tab = None, ""
            if page.url == self._detail_url:
                with suppress(Error):
                    page.go_back(wait_until='domcontentloaded', timeout=self.timeout)

    def _entry(self):
        if self.item.bbs:
            if not urlsplit(self.frame.url).path.endswith('/bbscircle/chapter') or not self.item.resource:
                raise NeedsUser("无法确认讨论卡片归属。")
            return self.root.evaluate_handle(r"""root => {
                const cards = [...root.querySelectorAll('[id=topicMainDiv].PublicCardBox')].filter(n=>
                    n.getClientRects().length && getComputedStyle(n).visibility !== 'hidden'
                    && !n.closest('[hidden],[inert],[aria-hidden=true]'));
                return cards.length===1 && /^\s*openTopicUrl\(\)\s*;?\s*$/.test(cards[0].getAttribute('onclick'))
                    ? cards[0] : null;
            }""", timeout=self.timeout)
        return self.root.evaluate_handle("""n => {
            const sel='.ans-discussion,.ans-discuss,.ans-topic,[data-topic-id],[data-discuss-id],'+
                'a[href*="topic" i],a[href*="discuss" i],[onclick*="discuss" i]';
            const links=[...n.querySelectorAll(sel)].filter(el=>el.getClientRects().length);
            const leaf=links.filter(el=>!links.some(x=>x!==el && el.contains(x)));
            return leaf.length===1 ? leaf[0] : !leaf.length && n.matches(sel) ? n : null;
        }""", timeout=self.timeout)

    def _open(self):
        entry = self._entry()
        try:
            node = entry.as_element()
            if not node:
                raise NeedsUser("无法唯一确定讨论入口。")
            if self.item.bbs:
                url, title = node.evaluate("""n => {
                    const titles = [...n.querySelectorAll('.cardRightTit')].filter(t=>
                        t.getClientRects().length && getComputedStyle(t).visibility !== 'hidden');
                    return [n.getAttribute('data'), titles.length===1 ? titles[0].innerText : ''];
                }""")
                self._entry_title = ' '.join(title.split())
                if (not url or bbs_resource(url, self.web.course) != self.item.resource
                        or not self._entry_title or self._entry_title != ' '.join(self.item.title.split())):
                    raise NeedsUser("讨论入口地址或话题已变化。")
            else:
                self._entry_title = node.inner_text().strip().removeprefix('讨论').strip()
            link = node.evaluate("n=>n.closest('a')?.href || ''")
            if link and not link.lower().startswith('javascript:'):
                _check_url(link, self.web.course)
            frame = self.frame
            old = frame.url
            pages = set(self.web.context.pages)
            self._guard()
            node.click(timeout=self.timeout)
        finally:
            entry.dispose()
        end = monotonic() + self.timeout / 1000
        while monotonic() < end:
            self.web.checkpoint()
            opened = [p for p in self.web.context.pages if p not in pages and p.opener() == self.web.page]
            if len(opened) > 1:
                raise NeedsUser("讨论入口打开多个窗口，请本人核对。")
            if opened:
                self._popup = opened[0]
                if self._popup.url != 'about:blank':
                    self._bind(self._popup.main_frame)
                    if self.item.bbs:
                        self._check_bbs()
                    return
            elif self.item.bbs:
                if self.web.page.url != self._initial or frame.is_detached() or frame.url != old:
                    raise NeedsUser("讨论入口跳转异常，请核实原章节。")
            elif self.web.page.url != self._initial:
                self._detail_url = self.web.page.url
                self._bind(self.web.page.main_frame)
                return
            elif not frame.is_detached() and (frame.url != old or frame.locator(
                    'textarea[placeholder="回复话题"],[data-placeholder="回复话题"]').count()):
                self._bind(frame)
                return
            self.web.page.wait_for_timeout(100)
        raise NeedsUser("未能打开对应话题详情。")

    def _check_bbs(self):
        if (not self._popup or self._popup.opener() != self.web.page or self._popup.main_frame != self.frame
                or not self.item.resource or bbs_resource(self.frame.url, self.web.course) != self.item.resource):
            raise NeedsUser("未能核实讨论详情与原入口是否一致。")

    def _probe(self, target=None):
        self._guard()
        if self.item.bbs:
            self._check_bbs()
        method = self.root.evaluate_handle if target else self.root.evaluate
        return method(_DETAIL, dict(uid=self._uid, target=target, bbs=self.item.bbs,
                                    expectedTitle=getattr(self, '_entry_title', ''),
                                    verified=self._verified), timeout=self.timeout)

    def _snapshot(self):
        info = self._probe()
        if self.item.bbs:
            if not info['topic'] or info['topic'] != self._entry_title:
                raise NeedsUser("讨论详情的置顶话题与原入口不一致。")
            info['id'] = self.item.resource
        else:
            info['id'] = self._identity(info.pop('ids'), require_detail=True)
        if (not self.item.resource and getattr(self, '_entry_title', info['topic']) != info['topic']):
            raise NeedsUser("无法核实话题详情与原入口的一致性。")
        if self._topic and info['topic'] != self._topic:
            raise NeedsUser("置顶话题已变化，请重新核实。")
        self._topic = info['topic']
        return info

    def _action(self, target, value=None):
        deadline = monotonic() + self.timeout / 1000
        handle = self._probe(target)
        try:
            node = handle.as_element()
            # 回复框的 input 事件之后，页面才异步启用或重新渲染发表按钮。
            while (target == 'button' and self.item.bbs and (not node or not node.is_enabled())
                   and monotonic() < deadline):
                self._require_open(value)
                self.frame.page.wait_for_timeout(100)
                handle.dispose()
                handle = self._probe(target)
                node = handle.as_element()
            if not node or not node.is_enabled():
                raise NeedsUser("回复话题区域不明确，已停止操作。")
            if target == 'editor':
                self._require_open("")
                node.fill(value, timeout=self.timeout)
                return
            self._check_action(node)
            if target == 'button':
                node.click(trial=True, timeout=self.timeout)
                self._require_open(value)
                self._begin_send()
                self._require_open(value)
                self._check_action(node)
            node.click(timeout=self.timeout)
        finally:
            handle.dispose()

    def _read_pages(self):
        deadline = monotonic() + self.timeout / 1000
        info = self._probe()
        while (not info['topic'] or (info['total'] is None and info['status'] == 'unknown')) and \
                monotonic() < deadline:
            self.frame.page.wait_for_timeout(120)
            info = self._probe()
        info = self._snapshot()
        paged = False
        # 只有完整加载全部顶层回复并核实作者后，才允许发出新回复。
        for _ in range(100):
            if self.item.bbs and info['status'] == 'unknown':
                # 等待列表、末页标记和输入框异步就绪，不连续点击尚未结束的翻页。
                while (info['busy'] or not info['detail'] or
                       (not info['more'] and not info['evidence'] and info['count'] != info['total'])):
                    if monotonic() >= deadline or info['status'] != 'unknown':
                        break
                    self.frame.page.wait_for_timeout(120)
                    info = self._snapshot()
            if not info['topic'] or not info['more'] or info['status'] != 'unknown':
                break
            if info['busy']:
                break
            previous = info['count']
            self._action('load')
            deadline = monotonic() + self.timeout / 1000
            while monotonic() < deadline:
                self.frame.page.wait_for_timeout(120)
                info = self._snapshot()
                if info['count'] > previous or info['status'] == 'replied':
                    paged = True
                    break
            else:
                break
        return info, paged

    def read(self):
        info, paged = self._read_pages()
        if (paged and info['status'] == 'unknown' and info['evidence'] and info['detail']
                and not info['draft'] and not self._sent and not self._verified):
            # 不能把同一份 DOM 的两次读取当成两轮核实。重载前再次检查草稿。
            before = self._snapshot()
            if before['evidence'] == info['evidence'] and before['detail'] and not before['draft']:
                self._popup.reload(wait_until='domcontentloaded', timeout=self.web.timeout)
                second, paged_again = self._read_pages()
                if (paged_again and second['status'] == 'unknown' and second['detail']
                        and not second['draft'] and second['evidence'] == info['evidence']):
                    self._verified = second['evidence']
                    second = self._snapshot()
                info = second
            else:
                info = before
        if info['status'] == 'open' and info['draft'].strip():
            info['status'] = 'unknown'
        result = {k: info[k] for k in ('id', 'topic', 'status')}
        if self.item.bbs and info['status'] == 'unknown':
            if info['draft'].strip():
                result['reason'] = "网页已有回复草稿，请先核对。"
            elif info['busy'] or info['more']:
                result['reason'] = "回复列表尚未加载完，请重试。"
            elif not info['detail']:
                result['reason'] = "未找到可用的「回复话题」输入框。"
            elif not info['complete']:
                result['reason'] = "回复编号或作者无法逐条核对，请重试。"
            else:
                result['reason'] = "回复统计与实际楼层不一致，复查未通过。"
        return result

    def _require_open(self, draft):
        info = self._snapshot()
        if not info['topic'] or info['status'] != 'open' or info['draft'].strip() != draft:
            raise NeedsUser("已有回复、草稿或话题状态发生变化，未发表。")

    def reply(self, text):
        if not self._topic or self._sent or not text.strip():
            raise NeedsUser("请先核实话题或已发出的回复。")
        self._require_open("")
        self._action('editor', text)
        try:
            self._action('button', text)
            deadline = monotonic() + self.timeout / 1000
            while monotonic() < deadline:
                if self._snapshot()['status'] == 'replied':
                    return 'replied'
                self.frame.page.wait_for_timeout(120)
        except (Error, NeedsUser):
            if not self._sent:
                raise
        return 'unknown'
