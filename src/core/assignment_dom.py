"""普通作业页的题目和选项。读取正文、定位点击目标、回读状态共用同一套行顺序。"""
import re

from src.core.choice_answers import truth_value


TYPE_NAMES = {"0": "单选题", "1": "多选题", "2": "填空题", "3": "判断题", "4": "简答题"}
_NUMBER = re.compile(r"^\s*\d+\s*(?:[.．、](?!\d)|(?=[(（【\[]\s*(?:单|多|判|填|简|选|不定)))\s*")
_TAG = re.compile(r"^[(（【\[]\s*((?:单项?|多项?|不定项)选择?题?|判断题?|对错题|填空题?|简答题?"
                  r"|选择题|问答题|论述题|计算题)"
                  r"(?:\s*[,，]?\s*\d+(?:\.\d+)?\s*分)?\s*[)）】\]]\s*")


def type_code(name: str, code: str = "") -> str:
    if code in TYPE_NAMES:
        return code
    for prefix, inferred in ((("单选", "单项选"), "0"), (("多选", "多项选", "不定项选"), "1"),
                             ("填空", "2"), (("判断", "对错"), "3"), ("简答", "4")):
        if (name or "").startswith(prefix):
            return inferred
    return code


def clean_stem(text: str) -> str:
    """只去除题号和题型，保留正文开头的括号、子题编号及小数。"""
    return " ".join(_TAG.sub("", _NUMBER.sub("", text)).split())


def read_block(block) -> dict:
    row = block.evaluate(_READ, None)
    line = _NUMBER.sub("", row["title"])
    tag = _TAG.match(line)
    name = tag[1] if tag else row["name"].strip("()（）【】[] ")
    code = type_code(name, row["code"])
    options = row["options"]
    if not code:
        if row["multiple"]:
            code = "1"
        elif len(options) == 2 and {truth_value(s) for s in options} == {True, False}:
            code = "3"
        elif options or "选择" in name:
            code = "0"
        elif row["editor"]:
            code = "4"
    if code not in ("0", "1", "3"):
        row["options"] = []
    row.update(code=code, name=TYPE_NAMES.get(code, name), stem=clean_stem(row["title"]))
    return row


def choice_target(block, index):
    return block.evaluate_handle(_READ, index).as_element()


def selected_indices(row: dict) -> set[int]:
    """回读表单真实值。随机选项的 data 可能与显示字母不同，多个值也可能已排序。"""
    chosen = set(row["chosen"])
    if row["stored"] is None:
        return chosen
    stored = re.sub(r"[\s,，、]+", "", row["stored"]).upper()
    keys = [k.strip().upper() for k in row["keys"]]
    if len(set(keys)) != len(keys) or "" in keys:
        raise ValueError("页面选项标识为空或重复")
    if not stored:
        saved = set()
    elif stored in keys:
        saved = {keys.index(stored)}
    elif row["code"] == "3" and (truth := truth_value(stored)) is not None:
        order = [truth_value(s) for s in row["options"]]
        if set(order) != {True, False}:
            raise ValueError("无法核对判断题的对错顺序")
        saved = {order.index(truth)}
    elif row["code"] == "1" and all(c in keys for c in stored):
        saved = {keys.index(c) for c in stored}
    else:
        raise ValueError("无法识别页面记录的选项值")
    if (chosen or row["hasState"]) and saved != chosen:
        raise ValueError("页面选中状态与表单记录不一致")
    return saved


# 学习通的 aria-hidden 标在可见题干或整个选项列表上，按实际渲染判断。
# .num_option 是字母标记，正文通常在旁边的 .answer_p，事件绑定在外层行。
_READ = r"""(block, target) => {
    const all = selector => Array.from(block.querySelectorAll(selector))
        .filter(n => n.closest('.questionLi') === block);
    const visible = n => n && n.getClientRects().length && !n.closest('[hidden],[inert]')
        && getComputedStyle(n).visibility !== 'hidden';
    const clean = s => (s || '').replace(/\s+/g,' ').trim();
    const type = block.querySelector('input[id^=answertype],input[name^=answertype]');
    const id = block.getAttribute('data') || block.dataset.questionId ||
        block.id.match(/^question_?([\w-]+)$/)?.[1] ||
        (type?.id || type?.name || '').match(/^answertype_?([\w-]+)$/)?.[1] || '';
    const heading = block.querySelector('.mark_name,.Zy_TItle,.question-title,[data-stem]') ||
        block.querySelector('h3');
    const marker = '.num_option,.num_option_dx';
    const native = 'input[type=radio],input[type=checkbox]';
    const rowSelector = '[qid],[onclick*="addChoice("],[onclick*="addMultipleChoice("],' +
        '[role=radio],[role=checkbox],.pc-QuesAnswerLst-listItem,.choice';
    const candidate = n => !heading?.contains(n) && !n.closest('[contenteditable=true],.edui-editor');
    const markers = all(marker).filter(n => candidate(n) && visible(n));
    const inputs = all(native).filter(candidate);
    const rows = [];
    function add(row, mark, input) {
        if (!visible(row) || !block.contains(row) || rows.some(r => r.row === row)) return;
        if (row.hasAttribute('qid') && row.getAttribute('qid') !== id) return;
        const control = visible(input) ? input : row;
        rows.push({row, mark, input, control});
    }
    if (markers.length) {
        for (const mark of markers) {
            const row = mark.parentElement.closest(rowSelector + ',li') || mark.parentElement;
            add(row, mark, row.querySelector(native));
        }
    } else if (inputs.length) {
        for (const input of inputs) {
            const row = input.closest('li') || input.labels?.[0] || input.closest('.choice,.option') || input;
            add(row, null, input);
        }
    } else {
        const alternatives = all(rowSelector + ',.option,.mark_letter > li,.Zy_ulTop > li,.answerList > li,[data-option]')
            .filter(n => candidate(n) && visible(n));
        for (const row of alternatives) {
            if (!alternatives.some(p => p !== row && p.contains(row))) add(row, null, null);
        }
    }
    if (target !== null) {
        const entry = rows[target];
        if (!entry || entry.row.closest('[disabled],[aria-disabled=true],.disabled') ||
                entry.input?.disabled) return null;
        return entry.control;
    }
    const checked = '.check_answer,.check_answer_dx,.check_answer_true,.check_answer_false,' +
        '.checked,.selected,.active,.on,[aria-checked=true],[aria-pressed=true],[aria-selected=true]';
    const options = [], keys = [], chosen = [];
    // 无单独标记时，只有连续的 A、B… 前缀才视为空格分隔的编号，保留英文冠词 A。
    const numbered = rows.every(({row}, i) =>
        clean(row.innerText).startsWith(String.fromCharCode(65+i) + ' '));
    for (const [i, {row, mark, input}] of rows.entries()) {
        const letter = String.fromCharCode(65+i);
        const key = mark?.getAttribute('data') || row.dataset.option || row.getAttribute('data') ||
            input?.getAttribute('value') || letter;
        keys.push(key);
        const body = row.querySelector('.answer_p,.after,.option-content,.option-text');
        let text = clean(row.innerText || row.getAttribute('aria-label') || input?.getAttribute('aria-label'));
        if (input && row === input) {
            // 旧版表单可能直接将文字放在 input 后面，没有 label。
            const adjacent = input.nextSibling;
            if (adjacent?.nodeType === Node.TEXT_NODE) text = clean(adjacent.textContent) || text;
            if (!text && key !== letter && !/^[a-z]$/i.test(key)) text = clean(key);
        }
        if (visible(body) && !body.contains(mark)) {
            text = clean(body.innerText);
        } else if (mark && mark !== row && text.startsWith(clean(mark.innerText))) {
            text = text.slice(clean(mark.innerText).length).trim();
        } else if (text.startsWith(letter)) {
            text = numbered ? text.slice(2).trim() : text.replace(/^[A-Z]\s*[.．、:：)]\s*/, '');
        }
        if (!text && /^(true|false)$/i.test(key)) text = key.toLowerCase() === 'true' ? '对' : '错';
        options.push(text);
        if (input ? input.checked : row.matches(checked) || row.querySelector(checked)) chosen.push(i);
    }
    const stored = all('input[type=hidden]').find(n => n.id === 'answer'+id || n.name === 'answer'+id) ||
        document.getElementById('answer' + id);
    const multiple = rows.some(({row,mark,input}) => input?.type === 'checkbox' ||
        mark?.matches('.num_option_dx') || row.matches('[role=checkbox],[onclick*="addMultipleChoice("]'));
    const code = type?.value || block.dataset.typeCode || rows[0]?.row.getAttribute('qtype') || '';
    return {
        id, code, name: block.getAttribute('typename') || heading?.querySelector('.colorShallow')?.innerText || '',
        title: clean(heading?.innerText || block.dataset.stem), options, keys, chosen, multiple,
        bareInputs: rows.every(({row,input}) => row === input),
        hasState: rows.some(({row,input}) => input || row.matches('[aria-checked],[aria-pressed]')),
        stored: stored?.matches('input[type=hidden]') ? stored.value : null,
        editor: !!block.querySelector('textarea,.edui-editor,[contenteditable=true]'),
        images: all('img').map(n => n.getAttribute('src') || n.dataset.original || n.dataset.src || '')
    };
}"""
