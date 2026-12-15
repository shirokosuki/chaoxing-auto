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

# 「课堂测试」与「章节测验」共用题目适配器。普通作业和考试不进入此入口。
QUIZ_LABEL = r"(?:章节|课堂|随堂|课后)(?:测验|测试|练习|习题)"

READ_TABS = r"""
() => {
    const visible = e => e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden';
    let tabs = [...document.querySelectorAll('[id^=dct]')].filter(e=>/^dct\d+$/.test(e.id) && visible(e));
    if (!tabs.length) {
        // 仅接受明确含视频和测验的页签组，避免点击侧栏的讨论/笔记。
        for (const bar of document.querySelectorAll('[role=tablist]')) {
            const group = [...bar.querySelectorAll('[role=tab][id]')].filter(e=>visible(e) &&
                /^[\w-]+$/.test(e.id) && /^(?:\d+\s*)?(视频|__QUIZ_LABEL__)$/.test(e.innerText.trim()));
            if (group.some(e=>e.innerText.includes('视频')) && group.some(e=>/__QUIZ_LABEL__/.test(e.innerText))) {
                tabs = group;
                break;
            }
        }
    }
    return tabs.map(e=>({id:e.id, selected:e.matches('.active,.cur,.on,.current,.selected,[aria-selected=true]'),
        quiz:/^(?:\d+\s*)?__QUIZ_LABEL__$/.test(e.innerText.trim())}));
}
""".replace("__QUIZ_LABEL__", QUIZ_LABEL)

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

# 课件与独立作业共用部分页面及样式。区分实际入口/提交按钮和「作业说明」一类提示。
# 只在当前附件内读取可见标记，避免把题干、答案或同页其他附件当成测验标题。
QUESTIONS = '.questionLi,.TiMu,.question-item,.questionItem,.work-question,[data-question-id],.mark_item'
_WORK_HINTS = r"""
root => {
    const question = '__QUESTIONS__';
    const visible = n => n.getClientRects().length && getComputedStyle(n).visibility !== 'hidden'
        && !n.closest('[hidden],[inert],[aria-hidden=true]');
    const outside = n => !n.closest(question) && visible(n);
    const headings = [...root.querySelectorAll('h1,h2,h3,header,.title,.work-title,.workTitle,'+
        '.ans-attach-title,button,[role=heading],.ans-job-title,.TestTitle_name,span,em,strong,div,p,a,b,dt,'+
        'input[type=submit],input[type=button]')]
        .filter(n => n.childElementCount < 5 && outside(n) && !n.querySelector(question))
        .map(n => (n.innerText || n.value || '').replace(/\s+/g,'')).filter(t => t && t.length<80);
    for (const n of root.childNodes) {
        if (n.nodeType === Node.TEXT_NODE && n.textContent.length < 80 && visible(root))
            headings.push(n.textContent.replace(/\s+/g,''));
    }
    const marker = '.ans-quiz,[data-quiz-id],[data-module="quiz"]';
    const veto = headings.some(t=>/考试|考卷|^提交试卷$/.test(t)) ? 'exam'
        : headings.some(t=>/^(?:本次|我的|提交|确认提交|课后|课程|查看|开始|继续|第[\d一二三四五六七八九十]+次)?作业(?:详情|列表|[一二三四五六七八九十\d]+)?$/.test(t)) ? 'homework' : '';
    return {veto, weak:headings.some(t=>/作业/.test(t)),
        quiz:(root.matches(marker) && outside(root)) || [...root.querySelectorAll(marker)].some(outside)
            || headings.some(t=>/^(?:\d+[.、]?)?__QUIZ_LABEL__(?:$|[:：\-（(]|待完成|已完成|已提交)/.test(t)),
        exercise:headings.some(t=>/^(?:精品)?习题(?:[一二三四五六七八九十百零\d（(]|$)/.test(t)),
        receipt:headings.some(t=>/^(?:已提交[，,]?)?(?:已提交|已批阅|待批阅|已批改|待批改|已交卷|已评分|提交成功|任务点已完成)$/.test(t)),
        questions:[...root.querySelectorAll(question)].some(visible)};
}
""".replace("__QUIZ_LABEL__", QUIZ_LABEL).replace("__QUESTIONS__", QUESTIONS)

# 只在正文卡片中查找任务。resource 只来自具体内容编号；页签、标题和
# 普通播放器路径仅能用于当前入口的定位，不能用于跨节去重。
READ_TASKS = r"""
() => {
    const workHints = __WORK_HINTS__;
    const markers = '.ans-job-icon, [aria-label^="任务点"], [data-task-status]';
    const wrapper = '.ans-attach-ct';
    const tasks = '[data-jobid], [data-job-id], [data-task-id], .ans-job-video, .ans-job-finished';
    const topics = '.ans-discussion, .ans-discuss, .ans-topic, [data-topic-id], [data-topicid], ' +
        '[data-discuss-id], [data-discussid], a[href*="topicid=" i], a[href*="discussid=" i], ' +
        'a[href*="/discussion" i], a[href*="/discuss/" i], [onclick*="discuss" i]';
    const tests = '.ans-work, .ans-quiz, [data-quiz-id], [data-work-id], [data-workid], [data-module="quiz"]';
    const embedded = topics + ', ' + tests;
    const media = Array.from(document.querySelectorAll('iframe, video'));
    const roots = new Set();
    for (const node of document.querySelectorAll([wrapper,tasks,markers,embedded,'iframe','video'].join(','))) {
        if (node.closest('.video-js .ans-videoquiz, .video-js .vjs-modal-dialog')) continue;
        const anchor = node.closest(wrapper) || node.closest(tasks + ',' + embedded);
        if (anchor) roots.add(anchor);
        else if (node.matches(markers)) roots.add(node.parentElement);
        else if (node.matches('video, iframe[data], iframe[jobid], iframe[objectid], iframe[module], ' +
                'iframe[src*="/modules/"], .ans-cc iframe')) roots.add(node);
    }

    // 同一附件中的标记和媒体属于同一项。若同一外层容器内有多项独立内容，
    // 无法确定归属的任务图标绝不能分派给任一视频。
    const rows = [];
    function locate(el) {
        const path = [];
        for (; el && el !== document.documentElement; el = el.parentElement) {
            const n = Array.prototype.indexOf.call(el.parentElement.children, el) + 1;
            path.unshift(':nth-child(' + n + ')');
        }
        return 'html > ' + path.join(' > ');
    }
    const clean = v => /^(0|-1|null|undefined|false|none)?$/i.test(String(v ?? '').trim())
        ? '' : String(v).trim();
    function read(el, frame, label, multiple=false) {
        const child = el.matches(embedded) ? el : frame ? frame.closest(embedded) : el.querySelector(embedded);
        const nodes = [...new Set([el,frame,label,child].filter(Boolean))];
        const meta = (...keys) => nodes.map(n => keys.map(k => n.getAttribute(k)).find(Boolean)).find(Boolean) || '';
        let data = {};
        try { data = JSON.parse(meta('data') || '{}') || {}; } catch {}
        const prop = data.property || {};
        const src = frame?.getAttribute('src') || frame?.querySelector('source')?.getAttribute('src')
            || child?.getAttribute('href') || el.getAttribute('href') || '';
        const params = {};
        try {
            if (src && !/^data:|^blob:/i.test(src))
                for (const [k,v] of new URL(src,location.href).searchParams) params[k.toLowerCase()] = v;
        } catch {}
        const obj = (...values) => {
            const valid = [...new Set(values.map(clean).filter(v => /^[\w.-]{1,200}$/.test(v)))];
            return valid.length === 1 ? valid[0] : '';
        };
        const job = clean(meta('data-jobid','data-job-id','jobid','data-task-id')
            || data.jobid || data.jobId || prop.jobid || params.jobid);
        const object = obj(meta('objectid','data-objectid','data-object-id'),data.objectid,data.objectId,
            prop.objectid,prop.objectId,params.objectid);
        const topic = obj(meta('topicid','topic-id','data-topic-id','data-topicid','discussid','data-discuss-id','data-discussid'),
            data.topicid,data.topicId,data.discussid,prop.topicid,prop.topicId,params.topicid,params.discussid);
        const workIds = [meta('workid','work-id','data-workid','data-work-id','data-quiz-id'),
            data.workid,data.workId,prop.workid,prop.workId,params.workid,params.quizid].map(clean).filter(Boolean);
        const work = obj(...workIds);
        const path = /^data:|^blob:/i.test(src) ? '' : src.split(/[?#]/)[0];
        const moduleTypes = [meta('module','data-module'),meta('data-type'),data.type,data.module];
        const type = [...moduleTypes,...nodes.map(n=>n.className),path].join(' ');
        const name = data.name || prop.name || meta('data-title') || el.querySelector(
           '.ans-attach-title, .ans-attach-name, .ans-job-title, .topic-title')?.textContent || meta('title') || '';
        const text = frame && el.querySelector(topics) && !frame.closest(topics)
            ? '' : String(el.innerText || '').trim().slice(0,128);
        const isVideo = !!frame?.matches('video') || /video|视频/i.test(type);
        const bbs = !multiple && !isVideo && frame?.matches('iframe[module="insertbbs" i]');
        const discussion = !isVideo && (topic || /discuss|ans-topic|讨论/i.test(type) || /^讨论(?:\s|$)/.test(text));
        const caption = name + ' ' + text.split(/\r?\n/).slice(0,3).join(' ');
        const evidence = type + ' ' + caption;
        // 文档名也可能叫「课堂测试.pdf」。明确的附件类型优先于标题。
        const fixed = /exam(?!ple)|考试|考卷/i.test(evidence) ? 'exam'
            : /homework|assignment|作业/i.test(evidence) ? 'homework'
            : /audio|音频|录音/i.test(type) || /\.(mp3|m4a|wav|aac)$/i.test(name) ? 'audio'
            : /read|book|阅读|图书/i.test(type) ? 'reading'
            : /document|insertdoc|ppt|pdf|文档|课件|(?:^|[\s/-])docx?(?:$|[\s/.-])/i.test(type)
                || /\.(pptx?|pdf|docx?|xlsx?)$/i.test(name) ? 'document' : '';
        const workModule = moduleTypes.some(s=>/^(?:work|exercise|习题)$/i.test(s))
            || /(?:^|\s)ans-(?:insert)?work(?:-online)?(?:$|\s)|\/ananas\/modules\/work(?:\/|$)/i.test(type);
        const quiz = !isVideo && !discussion && !fixed &&
            (work || /quiz|__QUIZ_LABEL__|\/modules\/work(?:\/|\s|$)/i.test(evidence));
        const other = fixed || /work|exercise|习题/i.test(type);
        // 普通课件的 iframe 也会附带 jobid。只有任务图标、状态或明确的任务容器
        // 能把普通视频提升为计入任务点的视频。其余附件保留原有的 job 识别。
        const marked = !!label || nodes.some(n=>n.matches('.ans-job-video, .ans-job-finished, [data-passed]'))
            || !!clean(meta('data-jobid','data-job-id','data-task-id'))
            || !!el.querySelector('.ans-job-finished') || (!isVideo && !!job && other);
        let kind = discussion ? 'discussion' : quiz ? 'quiz' : isVideo ? (marked ? 'video':'ordinary')
            : other ? 'other' : 'unknown';
        // 旧版曾用「other」或「quiz」生成无 jobid 的键。先保持原键，再让内层证据纠正类型。
        const candidate = kind === 'unknown' || kind === 'quiz' ||
            (kind === 'other' && (!fixed || fixed === 'homework'));
        const inspect = !!frame?.matches('iframe') && candidate;
        if ((kind === 'other' || kind === 'unknown') && !marked && !inspect) return;
        // 播放区间变化必须视为不同片段。同一资源的签名和临时 URL 不影响此键。
        const clip = [
            meta('data-cliptime','cliptime','data-clip-time') || data.clipTime || data.cliptime || prop.clipTime ||
                prop.cliptime || params.cliptime || '',
            meta('data-start','data-start-time','starttime','start') || data.startTime || prop.startTime ||
                params.starttime || params.start || '',
            meta('data-end','data-end-time','endtime','end') || data.endTime || prop.endTime ||
                params.endtime || params.end || '',
            src.match(/#t=([^&]+)/)?.[1] || ''
        ];
        const segment = object && JSON.stringify([object, ...clip]);
        const resource = kind === 'discussion' ? topic : kind === 'quiz' ? work : segment;
        const status = [label?.getAttribute('aria-label'),meta('data-task-status'),meta('data-passed'),
            label?.title,label?.textContent].map(s => s?.trim())
            .find(s => /[已未](完成|通过|达标|达成)|^(false|true|0|1|pending|unfinished|completed|passed)$/i.test(s)) || '';
        let passed = null;
        if (/未完成|未通过|未达标|未达成|^(false|0|pending|unfinished)$/i.test(status)) passed = false;
        else if (/已完成|已通过|已达标|已达成|^(true|1|completed|passed)$/i.test(status)
            || el.matches('.ans-job-finished') || label?.matches('.ans-job-finished')) passed = true;
        // 保持已标记任务的旧键。普通视频无可靠资源编号时，只标识当前入口。
        const target = frame || child || el;
        const route = locate(target);
        const fallback = target.id || route;
        let key = job || (kind === 'video' ? object || frame?.id || (src.startsWith('https:') ? path : '')
            : kind + ':' + (resource || fallback));
        const hints = candidate ? workHints(el) : {};
        if (candidate) {
            if (moduleTypes.some(s=>/^(?:homework|assignment|作业)$/i.test(s)) ||
                /\/(?:homework|assignment)/i.test(path)) hints.veto = 'homework';
            if (fixed === 'homework') hints.weak = true;
            if (moduleTypes.some(s=>/^quiz$/i.test(s))) hints.quiz = true;
            if (!inspect) {
                if (hints.veto) kind = 'other';
                else if (hints.quiz || (workModule && hints.exercise && hints.questions)) kind = 'quiz';
                else if (kind === 'quiz') kind = 'other';
            }
        }
        // 内嵌讨论常有 ans-job-finished 外框，即使不是任务点、本人未回复也会显示。
        // 先按附件编号等待内层话题加载，不使用外框状态推断用户操作。
        const bbsMid = bbs && /^[\w.-]{1,128}$/.test(clean(data.mid)) ? clean(data.mid) : '';
        const bbsLegacy = bbsMid && !job && !object && !frame.id && !label && !src.startsWith('https:')
            && kind === 'unknown' && marked;
        if (bbs) {
            kind = 'unknown';
            passed = null;
            if (bbsMid) key = 'insertbbs:' + bbsMid;
        }
        rows.push({key, bbs:!!bbs, bbsMid, bbsLegacy:!!bbsLegacy,
            name:String(name || (discussion ? text.replace(/^讨论\s*/,'') : '')).trim(),
            passed, kind, index:media.indexOf(frame), multiple, marked, route, inspect:inspect && !bbs,
            resource:kind === 'quiz' ? work : resource, hints, workIds,
            workToken:/^[a-f\d]{32}$/i.test(data.workid || '') ? data.workid : '',
            workTitle:typeof data.title === 'string' ? data.title.trim() : '',
            legacy:job || object, fixed:hints.veto || fixed, workModule});
    }
    for (const el of roots) {
        if (!el || el.closest('[hidden], [aria-hidden=true]') || !el.getClientRects().length) continue;
        const parent = el.parentElement?.closest(wrapper);
        if (!el.matches(wrapper) && parent && roots.has(parent)) continue;
        const outer = el.parentElement?.closest(embedded + ',' + tasks);
        if (!el.matches(wrapper) && ((outer && roots.has(outer)) || roots.has(el.parentElement))) continue;
        const owned = n => !el.matches(wrapper) || n.closest(wrapper) === el;
        const frames = el.matches('iframe,video') ? [el] : [...el.querySelectorAll('iframe,video')].filter(owned);
        const label = el.matches(markers) ? el : [...el.querySelectorAll(markers)].find(owned);
        if (frames.length > 1 && !label && !el.matches(tasks)) {
            for (const f of frames) read(f,f,null);
        } else {
            read(el,frames[0],label,frames.length>1);
        }
        // 一些版本把讨论入口和视频放在同一个附件容器中。不能让视频的完成图标
        // 变成讨论已回复的证据，也不能因已有视频而漏掉它下面的讨论。
        if (frames.length) {
            for (const card of el.querySelectorAll(topics)) {
                if (owned(card) && !card.parentElement.closest(topics) && card.getClientRects().length &&
                    !frames.some(f=>card.contains(f))) read(card,null,null);
            }
        }
    }
    return rows;
}
""".replace("__QUIZ_LABEL__", QUIZ_LABEL).replace("__WORK_HINTS__", _WORK_HINTS)

# 附件框架可能同时包含测验说明、子框架和题干。只读取身份标记和栏目标题，
# 不能用题目正文中出现的「课堂测试」或「作业」判断该页面的类型。
GRADED_PATH = "/work/selectworkquestionyipiyue"
READ_ATTACHMENT = r"""
() => {
    const hints = (__WORK_HINTS__)(document.body || document.documentElement);
    const path = location.pathname;
    if (/\/exam(?!ple)/i.test(path)) hints.veto = 'exam';
    if (/\/(?:homework|assignment)/i.test(path)) hints.veto = 'homework';
    const values = [...new URL(location.href).searchParams];
    const params = values.filter(([k])=>/^(?:work|quiz)id$/i.test(k)).map(([,v])=>v);
    const ids = [...params], hidden = [], attempts = [];
    for (const el of document.querySelectorAll('[data-quiz-id],[data-work-id],input[type=hidden]')) {
        if (el.closest('__QUESTIONS__')) continue;
        ids.push(el.dataset.quizId, el.dataset.workId);
        if (/^(?:work|quiz)id$/i.test(el.name || el.id)) {
            ids.push(el.value);
            if (el.type === 'hidden') hidden.push(el.value);
        }
        if (el.type === 'hidden' && /^(?:workanswerid|answerid)$/i.test(el.name || el.id))
            attempts.push(el.value);
    }
    // 阅卷页可以保留整卷题目和“重做”按钮。只认当前卷标题栏的完成标记。
    const review = path.toLowerCase().endsWith('__GRADED_PATH__');
    let reviewAttempt = '';
    if (review) {
        const visible = n => n.getClientRects().length && getComputedStyle(n).visibility !== 'hidden'
            && !n.closest('__QUESTIONS__,[hidden],[inert],[aria-hidden=true],[role=dialog],.AlertCon02');
        const headers = [...document.querySelectorAll('.newTestTitle')].filter(visible);
        const caption = selector => [...headers[0].querySelectorAll(selector)].filter(visible)
            .map(n=>n.innerText.replace(/\s/g,'')).join('|');
        const urlAttempts = values.filter(([k])=>/^workanswerid$/i.test(k)).map(([,v])=>v);
        const actual = attempts.filter(v=>v && v!=='0' && v!=='-1');
        if (headers.length === 1 && /^__QUIZ_LABEL__$/.test(caption('.TestTitle_name'))
                && /^(已完成|已批阅|已批改|已评分)$/.test(caption('.testTit_status.testTit_status_complete'))
                && actual.length && urlAttempts.length && /^\d+$/.test(actual[0])
                && new Set([...actual, ...urlAttempts]).size === 1) {
            reviewAttempt = actual[0];
            hints.receipt = true;
        }
    }
    return {...hints, workIds:ids.filter(v=>v && !/^(?:-1|0|null|undefined)$/i.test(v)),
        workModule:/\/ananas\/modules\/work(?:\/|$)/i.test(path),
        shared:review || /\/work\/(?:do|view)homework/i.test(path), review, reviewAttempt,
        verifiedId:params.find(v=>/^\d+$/.test(v) && hidden.includes(v)) || '',
        media:document.querySelector('.ans-discussion,.ans-discuss,.ans-topic,[data-topic-id],[data-discuss-id]')
            ? 'discussion' : document.querySelector('video') ? 'video' : document.querySelector('audio') ? 'audio' : ''};
}
""".replace("__WORK_HINTS__", _WORK_HINTS).replace("__QUESTIONS__", QUESTIONS).replace(
    "__GRADED_PATH__", GRADED_PATH).replace("__QUIZ_LABEL__", QUIZ_LABEL)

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

# 只在当前播放器所属范围内识别弹题。同页的作业、测验、讨论都有可能
# 包含单选框和提交按钮，不能在整页按这些通用控件判断。
QUIZ_ROOT = r"""
v => {
    if (!v.isConnected) return null;
    const visible = n => n.getClientRects().length && getComputedStyle(n).visibility !== 'hidden';
    const player = v.closest('.video-js, .vjs-player, [data-video-player], #video') || v.parentElement;
    const selector = '.ans-videoquiz, .ans-video-quiz, .video-quiz, .vjs-quiz, .video-answer';
    const roots = (node, query) => [...node.querySelectorAll(query)].filter(visible)
        .filter(el => !el.parentElement?.closest(query));
    const players = document.querySelectorAll('video').length;
    if (!player || player.querySelectorAll('video').length !== 1) return null;
    let list = roots(player,selector);
    if (!list.length && players === 1 && player.closest('.video-js,#video') && window !== top) {
        list = roots(document,selector).filter(e => !e.closest('.ans-attach-ct, .questionLi, form'));
    }
    if (!list.length && player.matches('.video-js, .vjs-player, [data-video-player], #video')) {
        list = roots(player,'.vjs-modal-dialog').filter(e => e.querySelector(
            '.ans-videoquiz-opt, .ans-videoquiz-title, #videoquiz-submit, input[type=radio], input[type=checkbox]'));
    }
    return list.length === 1 ? list[0] : null;
}
"""

VIDEO_STATE = r"""
v => {
    const quiz = !!(__QUIZ_ROOT__)(v);
    return {position: v.currentTime, duration: Number.isFinite(v.duration) ? v.duration : 0,
            paused: v.paused, ended: v.ended, hidden: document.hidden,
            quiz, error: v.error?.code || 0};
}
""".replace("__QUIZ_ROOT__", QUIZ_ROOT)
