# -*- coding: utf-8 -*-
"""反检测增强：隐藏 navigator.webdriver、真实 UA、去除 AutomationControlled 标记。

配合 Playwright 使用：
    stealth = StealthPatch()
    browser = p.chromium.launch(headless=True, args=stealth.browser_args())
    context = browser.new_context(**stealth.new_context_kwargs())
    page = context.new_page()
    stealth.apply_init_script(page)
    await page.goto(...)
"""
from __future__ import annotations

from src.utils.constants import CHROME_UA

# 注入脚本：在页面任何脚本运行前执行，抹除 headless/自动化特征。
# 要点（bot.sannysoft.com 等检测站逐项核对）：
#  1. navigator.webdriver -> 交给 --disable-blink-features=AutomationControlled：
#     该 flag 已使基线为 false 且无实例自有属性（_.has(navigator,'webdriver') 为 false），
#     无需（也绝不应）再用 defineProperty 造自有属性——那会让 _.has 为真而露馅。
#  2. navigator.plugins    -> 用 Object.create(PluginArray.prototype) 造真 PluginArray，
#     元素用 Object.create(Plugin.prototype) 造真 Plugin（instanceof + toString 双通过）。
#  3. navigator.languages  -> zh-CN/zh/en
#  4. window.chrome        -> {runtime:{}}（真 Chrome 才有）
#  5. navigator.permissions.query(notifications) -> state='prompt'；
#     Notification.permission -> 'default'（headless 默认 denied，会被判可疑状态）
#  6. WebGL vendor/renderer -> NVIDIA/ANGLE 形态（headless 下是 Google SwiftShader）
#  7. window.outerWidth/Height -> 伪装成 innerWidth/innerHeight（headless 下为 0）
STEALTH_JS = (
    "(() => {"
    # 2. 真实 PluginArray / Plugin
    "try{"
    "const _PProto=Plugin.prototype,_PAProto=PluginArray.prototype;"
    "const _mk=(n,f,d)=>{"
    "const p=Object.create(_PProto);"
    "const def={name:{value:n,enumerable:false,configurable:true},"
    "description:{value:d,enumerable:false,configurable:true},"
    "filename:{value:f,enumerable:false,configurable:true},"
    "version:{value:'',enumerable:false,configurable:true},"
    "length:{value:1,enumerable:false,configurable:true}};"
    "Object.defineProperties(p,def);return p;};"
    "const _items=[_mk('PDF Viewer','internal-pdf-viewer','Portable Document Format'),"
    "_mk('Chrome PDF Viewer','mhjfbmdgcfjbbpaeojofohoefgiehjai',''),"
    "_mk('Chromium PDF Viewer','mhjfbmdgcfjbbpaeojofohoefgiehjai',''),"
    "_mk('Native Client','internal-nacl-plugin','')];"
    "const _arr=Object.create(_PAProto);"
    "Object.defineProperty(_arr,'length',{value:_items.length,enumerable:false,configurable:true});"
    "_items.forEach((it,i)=>Object.defineProperty(_arr,i,{value:it,enumerable:false,configurable:true}));"
    "_arr.item=(i)=>_items[i]||null;"
    "_arr.namedItem=(n)=>{for(const x of _items){if(x.name===n)return x;}return null;};"
    "_arr.refresh=()=>{};"
    "Object.defineProperty(navigator,'plugins',{get:()=>_arr,configurable:true});"
    "}catch(e){}"
    # 3. languages
    "try{Object.defineProperty(navigator,'languages',{get:()=>['zh-CN','zh','en']});}catch(e){}"
    # 4. window.chrome
    "try{window.chrome=window.chrome||{runtime:{},loadTimes:function(){},csi:function(){}};}catch(e){}"
    # 5. permissions.query + Notification.permission
    "try{const _q=window.navigator.permissions.query.bind(window.navigator.permissions);"
    "window.navigator.permissions.query=(p)=>(p&&p.name==='notifications')"
    "?Promise.resolve({state:'prompt',onchange:null}):_q(p);}catch(e){}"
    "try{Object.defineProperty(Notification,'permission',{get:()=>'default'});}catch(e){}"
    # 6. WebGL vendor/renderer
    "try{const gp=WebGLRenderingContext.prototype.getParameter;"
    "WebGLRenderingContext.prototype.getParameter=function(k){"
    "if(k===37445)return 'Google Inc. (NVIDIA)';"
    "if(k===37446)return 'ANGLE (NVIDIA, NVIDIA GeForce GTX 1060 6GB Direct3D11 vs_5_0 ps_5_0, D3D11-24.20.100.6286)';"
    "return gp.call(this,k);};}catch(e){}"
    # 7. outerWidth/outerHeight
    "try{Object.defineProperty(window,'outerWidth',{get:()=>window.innerWidth});}catch(e){}"
    "try{Object.defineProperty(window,'outerHeight',{get:()=>window.innerHeight});}catch(e){}"
    "})()"
)

CHROMIUM_ARGS = [
    "--disable-blink-features=AutomationControlled",
    "--disable-infobars",
    "--no-sandbox",
    "--disable-dev-shm-usage",
    "--no-first-run",
    "--no-default-browser-check",
    "--window-size=1920,1080",
    "--disable-gpu",  # 关 GPU 走软件渲染，WebGL 仍由 JS 顶包
]


class StealthPatch:
    def __init__(self, user_agent: str = CHROME_UA, init_script: str = STEALTH_JS):
        self.user_agent = user_agent
        self.init_script = init_script

    def browser_args(self) -> list:
        """Chromium 启动参数（供 launch(args=...)）。"""
        return list(CHROMIUM_ARGS)

    def apply_init_script(self, page) -> None:
        """在页面加载前注入反检测脚本（需在 goto 前调用）。"""
        page.add_init_script(self.init_script)

    def new_context_kwargs(self, **extra) -> dict:
        """new_context 参数：真实 UA + 默认视口 + 可选覆盖。"""
        kw = {
            "user_agent": self.user_agent,
            "viewport": {"width": 1920, "height": 1080},
            "locale": "zh-CN",
        }
        kw.update(extra)
        return kw
