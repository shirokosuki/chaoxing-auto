"""学习通网页只读探测。按钮点击和媒体控制留在 Playwright 适配器中。"""

# 在章节目录和学习页右侧目录中使用相同的小节编号。不能拿目录圆点中的
# 数字当作视频总数，它也会计入文档、测验等任务。
CHAPTERS = (
    '.chapter_item, .posCatalog[id^="cur"], .posCatalog_select[id^="cur"], '
    '[id^="cur"]:has(> .posCatalog_name), '
    '[data-chapter-id], a[href*="studentstudy"][href*="chapterId" i]'
)

READ_CHAPTERS = r"""
nodes => nodes.flatMap((node, index) => {
    const title = node.querySelector('.posCatalog_name, .chapter_name, .catalog_name, '
        + '.chapter_title, .chapterText, .chapterNumber ~ span, a[title]');
    const action = node.getAttribute('onclick') || title?.getAttribute('onclick') || '';
    const href = node.getAttribute('href') || title?.getAttribute('href') || '';
    const key = node.id.match(/^cur(\d+)$/)?.[1] || node.dataset.chapterId
        || node.getAttribute('knowledgeid') || node.getAttribute('chapterid')
        || href.match(/[?&](?:knowledge|chapter)id=(\d+)/i)?.[1]
        || action.match(/toOld\s*\(\s*['"]?\d+['"]?\s*,\s*['"]?(\d+)/)?.[1];
    const locked = !!node.querySelector('.lock, .catalog_lock, .chapter_lock, [title*="未解锁"]')
        || node.matches('.locked, .lock, [aria-disabled=true]')
        || /未解锁|尚未开放|章节已锁/.test(node.title);
    if (!node.dataset.chapterId && !node.id.startsWith('cur') && !action && !href && !locked)
        return [];
    if (node.querySelector('.chapter_Thats_bnt') && !action && !href && !locked) return [];
    const name = title?.getAttribute('title') || node.title || title?.textContent || node.textContent;
    const number = node.querySelector('.chapterNumber, .catalog_sbar, .chapter_num')?.textContent?.trim();
    const cleaned = (name || '').replace(/\s+/g, ' ').trim();
    return [{index, key, title: (number && !cleaned.startsWith(number) ? number + ' ' : '') + cleaned,
        zero: /^(0|已完成)$/.test(node.querySelector('.catalog_task')?.textContent.trim())
            || !!node.querySelector('.catalog_state.icon_yiwanc'),
        locked, current: node.matches('.posCatalog_active,[aria-current=true],.active')}];
})
"""

READ_TABS = r"""
() => Array.from(document.querySelectorAll('[id^=dct]'))
    .filter(e => /^dct\d+$/.test(e.id) && e.getClientRects().length)
    .map(e => ({id: e.id, selected: e.matches('.active, .cur, .on, [aria-selected=true]')}))
"""

EMPTY_CONTENT = r"""
zeroCount => {
    const busy = document.querySelectorAll('[aria-busy=true], .loading:only-child');
    if (document.readyState === 'loading' ||
        Array.from(busy).some(e => e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden')) return false;
    const text = (document.body?.innerText || '').trim();
    if (/加载失败|未解锁|未开放|网络异常|登录失效|请先完成|身份验证/.test(text)) return false;
    if (document.querySelector('.ans-cc .ans-attach-ct iframe[objectid]:not([jobid])')) return true;
    if (/加载中/.test(text)) return false;
    if (document.querySelector('.ans-attach-ct, .ans-ueditor, .ans-empty')) return true;
    if (document.querySelector('.ans-cc') && (zeroCount || text)) return true;
    if (/^(当前章节)?暂无(课程)?(内容|任务点|学习资料)[。！! ]*$/.test(text)) return true;
    // 目录数字不能单独证明任务数为零。需卡片已加载、仅有正文且没有待加载的附件。
    return zeroCount && !!text && !!document.querySelector('p, article')
        && !document.querySelector('iframe, video, [jobid], [data-jobid], [data-task-id]');
}
"""

# 每一行仅取自己所属的任务图标。跨域播放器由 Playwright 根据 iframe
# 元素定位，不依赖页面脚本变量、播放器内部对象或站点的上报接口。
READ_TASKS = r"""
() => {
    const host = '.ans-attach-ct, [data-jobid], [data-job-id], [data-task-id], .ans-job-video';
    const markers = '.ans-job-icon, [aria-label^="任务点"], [data-task-status]';
    const media = 'iframe, video';
    const attachments = Array.from(document.querySelectorAll(media));
    const roots = new Set();
    for (const el of document.querySelectorAll(host + ', ' + markers + ', ' + media)) {
        const anchor = el.closest('.ans-attach-ct') || el.closest(host);
        if (anchor) roots.add(anchor);
        else if (el.matches(markers)) roots.add(el.parentElement);
        else if (el.matches('iframe[data], iframe[jobid]')) roots.add(el);
    }
    const rows = [];
    for (const el of roots) {
        const label = el.matches(markers) ? el : el.querySelector(markers);
        const frame = el.matches(media) ? el : el.querySelector(media);
        const meta = name => [el, frame, label].map(e => e?.getAttribute(name)).find(Boolean);
        let data = {};
        try { data = JSON.parse(frame?.getAttribute('data') || '{}') || {}; } catch {}
        const src = frame?.getAttribute('src') || frame?.querySelector('source')?.getAttribute('src') || '';
        const rawJob = meta('data-jobid') || meta('data-job-id') || meta('jobid') || meta('data-task-id')
            || data.jobid || data.jobId || data.property?.jobid || src.match(/[?&]jobid=([^&#]+)/i)?.[1];
        const job = /^(?:0|-1|null|undefined|false)?$/i.test(String(rawJob).trim()) ? null : rawJob;
        const object = meta('objectid') || meta('data-objectid') || data.objectid || data.objectId
            || data.property?.objectid || src.match(/[?&]objectid=([^&#]+)/i)?.[1];
        if (!label && !job && !el.matches('.ans-job-finished, .ans-job-video')) continue;
        const type = [meta('module'), meta('data-type'), data.type, data.module, label?.className,
                      el.className, frame?.className, src.split('?')[0]].join(' ');
        const video = !!frame?.matches('video') || /video|视频/i.test(type);
        const other = /work|quiz|exam|document|insertdoc|ppt|audio|read|pdf|book|测验|文档|作业/i.test(type);
        const name = data.name || data.property?.name || meta('data-title') || el.querySelector(
           '.ans-attach-title, .ans-job-title, .ans-attach-name')?.textContent || meta('title') || '';
        const status = [label?.getAttribute('aria-label'), meta('data-task-status'),
            meta('data-passed'), label?.title, label?.textContent].map(s => s?.trim())
            .find(s => /[已未](完成|通过|达标|达成)|^(false|true|0|1|pending|unfinished|completed|passed)$/i.test(s)) || '';
        let passed = null;
        if (/未完成|未通过|未达标|未达成|^(false|0|pending|unfinished)$/i.test(status)) passed = false;
        else if (/已完成|已通过|已达标|已达成|^(true|1|completed|passed)$/i.test(status)
            || el.matches('.ans-job-finished') || !!el.querySelector('.ans-job-finished')) passed = true;
        const key = job || object || frame?.id || (src.startsWith('https:') ? src.split('?')[0] : '');
        rows.push({key: String(key || ''), name: String(name).trim(), passed,
            kind: video ? 'video' : other ? 'other' : 'unknown',
            index: attachments.indexOf(frame), multiple: !el.matches(media) && el.querySelectorAll(media).length > 1});
    }
    return rows;
}
"""

INTERRUPTION = r"""
() => {
    const visible = e => e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden';
    const any = s => Array.from(document.querySelectorAll(s)).some(visible);
    if (any('form#loginForm, #loginForm input[type="password"], #passportLogin'))
        return '登录已失效，请在学习通窗口重新登录。';
    if (any('iframe[src*="captcha"], .captcha-verify, .face-verify, #faceRecognition'))
        return '需要本人完成学习通验证。';
    const boxes = document.querySelectorAll('[role=dialog], .layui-layer-content, .popDiv, '
        + '.maskDiv, .dialog, .alertWindow, .vjs-modal-dialog, .ans-modal, .error-msg');
    for (const el of Array.from(boxes).filter(visible)) {
        const text = el.innerText;
        if (/请.*登录|重新登录|登录.*失效|人脸识别|扫码验证|身份验证|验证码|多端登录|其他设备/.test(text))
            return '学习通要求重新登录或验证身份，请在原窗口处理。';
        if (/切换窗口|回到.*(页面|窗口)|前台播放|离开.*页面/.test(text))
            return '课程要求在前台播放，请返回播放窗口。';
        if (/请先完成.*(章节|任务|测验)|章节.*未解锁/.test(text))
            return '请先完成学习通要求的前置任务。';
    }
    return '';
}
"""

VIDEO_STATE = r"""
v => {
    const root = document.querySelectorAll('video').length === 1 ? document : (v.closest('.video-js') || v.parentElement);
    const visible = e => e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden';
    const quiz = Array.from(root.querySelectorAll('.ans-videoquiz, .ans-videoquiz-opt, .ans-videoquiz-title, '
        + '.ans-video-quiz, .video-quiz, .vjs-quiz, .video-answer, .ans-attach-ct .question, '
        + '.vjs-modal-dialog input[type=radio], .vjs-modal-dialog input[type=checkbox]')).some(visible);
    return {position: v.currentTime, duration: Number.isFinite(v.duration) ? v.duration : 0,
            paused: v.paused, ended: v.ended, hidden: document.hidden,
            quiz, error: v.error?.code || 0};
}
"""
