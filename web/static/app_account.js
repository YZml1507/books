/* R199：账号 / 记忆卡 / 排盘历史 / 备份导入导出懒 chunk。
 * 首屏拆礼物与抽签不需要这一整段；进「我的」/「排盘历史」时由
 * app.js 的 _loadAccountJs() 按需注入。正常网络首屏互动窗口后
 * 空闲恢复云同步；慢网/省流量只按真实进入加载。 */
/* ── 排盘历史（2026-08-28 水墨改版 C2）：列表 / 复看 / 删除 / 导出 ── */
(function () {
  'use strict';
  async function phFetch(url, opts) {
    opts = opts || {};
    opts.headers = _ownerHdr(opts.headers);
    /* R228k：与 api() 同款的 20s 超时——raw fetch 也不能让排盘历史
     * 的 busy/在途态永远卡住。
     * R230l（R24-P3-1）：AbortSignal.timeout 需 2022 中后浏览器——
     * 老 Android WebView/旧 Safari 上此前无任何超时，挂起连接=永卡
     * busy。补 api() 同款 AbortController+setTimeout 回退。 */
    opts = opts || {};
    var _ctl = null, _t = null;
    if (!opts.signal) {
      if (typeof AbortSignal !== 'undefined' && AbortSignal.timeout) {
        opts.signal = AbortSignal.timeout(API_TIMEOUT_MS);
      } else if (typeof AbortController !== 'undefined') {
        _ctl = new AbortController();
        _t = setTimeout(function () { _ctl.abort(); }, API_TIMEOUT_MS);
        opts.signal = _ctl.signal;
      }
    }
    var r;
    try {
      r = await fetch(url, opts);
    } finally {
      if (_t) clearTimeout(_t);
    }
    if (!r.ok) {
      let m = '这条记录找不到了，刷新列表看看';
      /* R230v（R34-#22）：422 的 detail 是 pydantic 数组——取首条 msg，
       * 不再落进「没查到」的误导文案。
       * R2349j（R71-P2）：拿到的串先过人话化（405「Method Not Allowed」
       * 等透传、英文 msg 兜底都被吃掉）。 */
      try { const j = await r.json();
        if (j && typeof j.detail === 'string') m = j.detail;
        else if (j && Array.isArray(j.detail) && j.detail.length &&
                 j.detail[0] && j.detail[0].msg) m = j.detail[0].msg;
        m = _humanizeErr(m);
      } catch (e) {}
      /* R2400（R139-P1-2）：裸 Error 没有 .status——下游 401/403
       * 「门匙失效不走镜像」判据从此真的够得着。 */
      /* R4927（用户直报）：排盘台账不走 api()，401 原只吐裸
       * 「需要钥匙才能进来哦」——同款门匙浮层补上。 */
      if (r.status === 401 && typeof _gateOverlay === 'function') {
        _gateOverlay();
      }
      var _err = new Error(m);
      _err.status = r.status;
      throw _err;
    }
    return r.json();
  }
  /* R3441「小满记得」：本地数据面可视化——localStorage 里的个人
   * 数据按族摆出来，每组可单独「忘掉」。分族口径与 wipe 清单同
   * 源（下面对齐 22788-22842 段）；账号凭据/小锁哈希/偏好不在这
   * 张卡管（归各自面板+「忘掉我的数据」）。 */
  var _MEM_GROUPS = [
    { id: 'me', icon: '#i-user', label: '你的档案',
      re: /^me$/,
      sum: function () {
        var m = _meGet('me');
        if (!m || (!m.y && !m.n)) return '还没填';
        var b = [];
        if (m.n) b.push(m.n);
        if (m.y && m.m && m.d) {
          b.push(m.y + '年' + m.m + '月' + m.d + '日' +
            (m.lunar ? '（农历）' : ''));
        }
        /* R28-e：m.g 是内部码（f/m），直接拼进摘要就是「· f ·」——
           用户在原话里点过这类裸码难看，转成中文再出。 */
        if (m.g) b.push(_genderCode(m.g) === 'm' ? '男生' : '女生');
        if (m.y && (m.h == null || m.h === '')) b.push('时辰不知道');
        return b.join(' · ');
      } },
    { id: 'rel', icon: '#i-heart', label: '在意的人',
      re: /^(me:partner|couple:|mochi:)/,
      sum: function () {
        var b = [];
        if (_meGet('me:partner')) b.push('存了 TA 的档案');
        var _mb = 0;
        try {
          var _bj = JSON.parse(localStorage.getItem('mochi:board') || '[]');
          _mb = Array.isArray(_bj) ? _bj.length : 0;
        } catch (eMB) {}
        if (_mb) b.push('默契榜 ' + _mb + ' 条');
        try {
          if (localStorage.getItem('mochi:hosts')) b.push('出过默契题');
        } catch (eMH) {}
        return b.join(' · ') || '还没有';
      } },
    { id: 'mind', icon: '#i-thought', label: '心事',
      re: /^(mood:|moodlv:|moodjar:|journal:|shred:|wishbottle|wishfulfilled|futureLetters|mantraFav|mood:dream:|pattern:seen)/,
      sum: function () {
        var n = 0;
        _xmKeys().forEach(function (k) {
          if (/^mood:\d{4}-\d{2}-\d{2}$/.test(k)) n++;
        });
        var fl = 0;
        try {
          var _fj = JSON.parse(localStorage.getItem('futureLetters') || '[]');
          fl = Array.isArray(_fj) ? _fj.length : 0;
        } catch (eFL) {}
        var wb = 0;
        try {
          var _wj = JSON.parse(localStorage.getItem('wishbottle') || 'null');
          if (_wj && typeof _wj === 'object') {
            /* R3452（审-P1-3）：wishbottle 单对象 {t,c,ts,ny?}——
             * Object.keys 把元数据全算成愿望（1 愿显 3）。与满月
             * 复盘卡同口径：主愿+跨年子愿各一条，数组兑底。 */
            wb = Array.isArray(_wj) ? _wj.length
              : ((_wj.t ? 1 : 0) + ((_wj.ny && _wj.ny.t) ? 1 : 0));
          }
        } catch (eWB) {}
        var mf = 0;
        try {
          var _mj = JSON.parse(localStorage.getItem('mantraFav') || '[]');
          mf = Array.isArray(_mj) ? _mj.length : 0;
        } catch (eMF) {}
        var b = [];
        if (n) b.push('记过 ' + n + ' 天心情');
        if (fl) b.push('写过 ' + fl + ' 封信');
        if (wb) b.push('许过 ' + wb + ' 个愿望');
        if (mf) b.push('收过 ' + mf + ' 句咒语');
        return b.join(' · ') || '还没有';
      } },
    { id: 'rit', icon: '#i-sparkle', label: '打卡与仪式',
      /* R3558（审）：pattern:seen 小规律已读标属仪式族——漏收
       * 时「忘掉打卡仪式」后规律弹标幸存复弹。 */
      re: /^(checkin:|checkinBuff:|checkinCeleb:|dailyRevealed:|ritual:|qian:|ansb:|manifest:|muyu:|pilePick:|weeklyLetter:|monthlyLetter:|wq:|ckms:seen|pattern:seen|anniv:seen:|hugin|hugout|hugseen|tr:hist|tr:collect:|dday:|es:|esPeakTip|hwCloseTip|tqCloseTip|cyCloseTip|st:cur|st:last|ckY:|ckBest:|mdY:|jrY:|yearlyLetter:)/,
      sum: function () {
        var cd = 0, qn = 0, mf = 0, my = 0;
        _xmKeys().forEach(function (k) {
          if (/^checkin:\d{4}-\d{2}-\d{2}$/.test(k)) cd++;
          if (/^manifest:\d{4}-\d{2}-\d{2}$/.test(k)) mf++;
        });
        try {
          var _qh = JSON.parse(localStorage.getItem('qian:hist') || '[]');
          qn = Array.isArray(_qh) ? _qh.length : 0;
        } catch (eQH) {}
        try { my = parseInt(localStorage.getItem('muyu:total') || '0', 10) || 0; }
        catch (eMY) {}
        /* R3578：仪式族摘要带攒下的好运数——社交足迹摆出来
         * 给看给删（同族忘=同族删，hugin/hugseen 已在 re）。 */
        var hg = 0;
        try { hg = parseInt(localStorage.getItem('hugin') || '0', 10) || 0; }
        catch (eHG) {}
        var b = [];
        if (cd) b.push('打过 ' + cd + ' 天卡');
        if (qn) b.push('抽过 ' + qn + ' 次签');
        if (mf) b.push('念过 ' + mf + ' 天咒语');
        if (my) b.push('敲过 ' + my + ' 下木鱼');
        if (hg) b.push('收到 ' + hg + ' 个好运');
        /* R3591：递出数同族（忘掉即双删，摘要两端都报）。 */
        var hgo = 0;
        try { hgo = parseInt(localStorage.getItem('hugout') || '0', 10) || 0; }
        catch (eHO3) {}
        if (hgo) b.push('递出 ' + hgo + ' 次好运');
        /* R120：牌册收集也是仪式族 personal data——给看再给删。 */
        var _tcN = 0;
        try { _tcN = Object.keys(_tarotCollectionLoad()).length; } catch (eTCN) {}
        if (_tcN) b.push('点亮 ' + _tcN + ' 张牌');
        return b.join(' · ') || '还没有';
      } },
    { id: 'chat', icon: '#i-chat', label: '聊过的天',
      re: /^(chat:|chatTranscript)/,
      sum: function () {
        var s = 0, t = 0;
        _xmKeys().forEach(function (k) {
          if (k.indexOf('chatTranscript') === 0) s++;
        });
        try {
          for (var i = 0; i < sessionStorage.length; i++) {
            var sk = sessionStorage.key(i);
            /* R3448（审-P2）：chatTranscript:lastsid 是会话锚指针
             * 不是一段对话——计数排除。 */
            if (sk && sk.indexOf('chatTranscript') === 0 &&
                sk !== 'chatTranscript:lastsid') s++;
          }
        } catch (eSS) {}
        try {
          var _tj = JSON.parse(localStorage.getItem('chat:topics') || '{}');
          t = (_tj && typeof _tj === 'object') ? Object.keys(_tj).length : 0;
        } catch (eTP) {}
        var b = [];
        if (s) b.push(s + ' 段对话');
        if (t) b.push(t + ' 个话题');
        return b.join(' · ') || '还没有';
      } },
    /* R3450（审-P2）：使用足迹族——「来过几次/上次看哪页/提醒
     * 钟点」这些她用来记你的键，也该摆出来给看给删。账号
     * 凭据/口令锁/主题/UI 偏好不在此列（非个人足迹，各有
     * 本家开关）。 */
    { id: 'trk', icon: '#i-footsteps', label: '来过的足迹',
      re: /^(rlast:|usage:|remind:|visits$|visit:first$|udY:|welcomed$|notify:time$|returnBannerDismissed$|acctCareDismissed$)/,
      sum: function () {
        var b = [];
        var v = 0;
        /* R4938（外部评测）：visits 是日期集（"2026-10-07,…"）——
         * parseInt 只读到年份当次数，「来过 2026 次」；
         * 数条目才是真实来访天数。 */
        try {
          v = String(localStorage.getItem('visits') || '')
            .split(',').filter(Boolean).length;
        } catch (eV) {}
        if (v) b.push('来过 ' + v + ' 天');
        var _last = '';
        _xmKeys().forEach(function (k) {
          if (k.indexOf('rlast:') === 0) {
            var d = localStorage.getItem(k) || '';
            if (/^\d{4}-\d{2}-\d{2}$/.test(d) && d > _last) _last = d;
          }
        });
        if (_last) {
          /* R3452（审-P2-2）：日位剥前导零（10月04日→10月4日）。 */
          var _md2 = _last.slice(5).split('-');
          b.push('上次来是 ' + (+_md2[0]) + '月' + (+_md2[1]) + '日');
        }
        return b.join(' · ') || '还没有';
      } }
  ];
  function _xmKeys() {
    var ks = [];
    try {
      for (var i = 0; i < localStorage.length; i++) {
        var k = localStorage.key(i);
        if (k) ks.push(k);
      }
    } catch (e) {}
    return ks;
  }
  /* R73（用户实测 2026-11-18）：「愿望 1 个」「3 段对话」只是计数，
   * 点开摘要行要看见到底存了什么。各族 detail() 返回纯文本行数组
   * （渲染时统一 esc）——口径与 sum() 同源，同样 try 兜底。 */
  var _MEM_DETAIL = {
    me: function () {
      var m = _meGet('me') || {};
      var L = [];
      if (m.n) L.push('昵称：' + m.n);
      if (m.y && m.m && m.d) {
        L.push('生辰：' + m.y + ' 年 ' + m.m + ' 月 ' + m.d + ' 日' +
          (m.lunar ? '（' + m.lunar + '）' : '（公历）'));
      }
      L.push('性别：' + (_genderCode(m.g) === 'm' ? '男生' : '女生'));
      L.push('时辰：' + ((m.h == null || m.h === '') ?
        '不知道' : m.h + ' 时'));
      return L;
    },
    rel: function () {
      var L = [];
      var p = _meGet('me:partner');
      if (p) {
        L.push('TA：' + (p.n || '没起名') +
          (p.y && p.m && p.d ? ' · ' + p.y + '-' + p.m + '-' + p.d : '') +
          (_genderCode(p.g) === 'm' ? ' · 男生' : _genderCode(p.g) === 'f' ? ' · 女生' : ''));
      }
      try {
        var b = JSON.parse(localStorage.getItem('mochi:board') || '[]');
        if (Array.isArray(b)) {
          b.forEach(function (x) {
            if (x && typeof x === 'object' && typeof x.n === 'string') {
              L.push('默契榜：' + x.n + ' 拿了 ' + x.s + ' 分');
            }
          });
        }
      } catch (eB) {}
      try { if (localStorage.getItem('mochi:hosts')) L.push('出过默契题'); }
      catch (eH) {}
      return L;
    },
    mind: function () {
      var L = [];
      var days = [];
      _xmKeys().forEach(function (k) {
        if (/^mood:\d{4}-\d{2}-\d{2}$/.test(k)) days.push(k.slice(5));
      });
      days.sort();
      if (days.length) L.push('点亮过的心情：' + days.join('、'));
      try {
        var fl = JSON.parse(localStorage.getItem('futureLetters') || '[]');
        if (Array.isArray(fl)) {
          fl.forEach(function (lt) {
            if (!lt || typeof lt !== 'object') return;
            var _s = String(lt.text || '').replace(/\s+/g, ' ')
              .slice(0, 40);
            L.push((lt.opened ? '已收的信' : '在途的信') + '：' + _s +
              (lt.deliver ? '（' + lt.deliver + ' 送达）' : ''));
          });
        }
      } catch (eF) {}
      try {
        var w = JSON.parse(localStorage.getItem('wishbottle') || 'null');
        var ws = [];
        if (Array.isArray(w)) ws = w;
        else if (w && typeof w === 'object') {
          if (w.t) ws.push(w);
          if (w.ny && w.ny.t) ws.push(w.ny);
        }
        ws.forEach(function (x) {
          if (x && typeof x === 'object' && x.t) {
            L.push('愿望：' + String(x.t).slice(0, 40));
          }
        });
      } catch (eW) {}
      try {
        var mf = JSON.parse(localStorage.getItem('mantraFav') || '[]');
        if (Array.isArray(mf)) {
          mf.slice(0, 8).forEach(function (x) {
            if (x && typeof x === 'object' && x.t) {
              L.push('咒语：' + String(x.t).slice(0, 30) +
                (x.d ? '（' + x.d + '）' : ''));
            }
          });
        }
      } catch (eM) {}
      return L;
    },
    rit: function () {
      var L = [];
      var cd = [], mf = [];
      _xmKeys().forEach(function (k) {
        if (/^checkin:\d{4}-\d{2}-\d{2}$/.test(k)) cd.push(k.slice(8));
        if (/^manifest:\d{4}-\d{2}-\d{2}$/.test(k)) mf.push(k.slice(9));
      });
      cd.sort(); mf.sort();
      if (cd.length) L.push('打过卡的日子：' + cd.join('、'));
      try {
        var qh = JSON.parse(localStorage.getItem('qian:hist') || '[]');
        if (Array.isArray(qh)) {
          qh.forEach(function (x) {
            if (x && typeof x === 'object' && x.d) {
              L.push('求签：' + x.d + ' 第 ' + x.n + ' 签');
            }
          });
        }
      } catch (eQ) {}
      if (mf.length) L.push('念过咒的日子：' + mf.join('、'));
      var my = parseInt(localStorage.getItem('muyu:total') || '0', 10) || 0;
      if (my) L.push('木鱼敲了 ' + my + ' 下');
      var hg = parseInt(localStorage.getItem('hugin') || '0', 10) || 0;
      if (hg) L.push('收到好运 ' + hg + ' 个');
      var hgo = parseInt(localStorage.getItem('hugout') || '0', 10) || 0;
      if (hgo) L.push('递出好运 ' + hgo + ' 次');
      return L;
    },
    chat: function () {
      var L = [];
      var keys = [];
      _xmKeys().forEach(function (k) {
        if (k.indexOf('chatTranscript') === 0 &&
            k !== 'chatTranscript:lastsid') keys.push(k);
      });
      try {
        for (var i = 0; i < sessionStorage.length; i++) {
          var sk = sessionStorage.key(i);
          if (sk && sk.indexOf('chatTranscript') === 0 &&
              sk !== 'chatTranscript:lastsid' && keys.indexOf(sk) < 0) {
            keys.push(sk);
          }
        }
      } catch (eS) {}
      keys.sort();
      keys.forEach(function (k) {
        var n = 0, first = '';
        try {
          var a = JSON.parse(localStorage.getItem(k) || '[]');
          if (Array.isArray(a)) {
            n = a.length;
            for (var j = 0; j < a.length; j++) {
              if (a[j] && a[j].role === 'user' && a[j].text) {
                first = String(a[j].text).replace(/\s+/g, ' ')
                  .slice(0, 24);
                break;
              }
            }
          }
        } catch (eT) {}
        L.push('一段对话 · ' + n + ' 句' + (first ? '：「' + first + '…」' : ''));
      });
      try {
        if (typeof _chatTopicsArr === 'function') {
          _chatTopicsArr().forEach(function (x) {
            if (x && x.t) L.push('聊过：' + x.t + (x.d ? '（' + x.d + '）' : ''));
          });
        }
      } catch (eP) {}
      return L;
    },
    trk: function () {
      var L = [];
      try {
        var v = String(localStorage.getItem('visits') || '')
          .split(',').filter(Boolean);
        if (v.length) {
          L.push('来过的日子：' + v.slice(-15).join('、') +
            (v.length > 15 ? ' 等 ' + v.length + ' 天' : ''));
        }
      } catch (eV) {}
      _xmKeys().forEach(function (k) {
        if (k.indexOf('rlast:') === 0) {
          var d = '';
          try { d = localStorage.getItem(k) || ''; } catch (eR) {}
          var pg = k.slice(6);
          L.push('上次看' + _rlastLabel(pg) + '：' +
            (/^\d{4}-\d{2}-\d{2}$/.test(d) ? d : '刚看过'));
        }
      });
      try {
        _xmKeys().forEach(function (k) {
          if (k.indexOf('remind:') === 0) {
            var rv = '';
            try { rv = localStorage.getItem(k) || ''; } catch (eR2) {}
            L.push('提醒钟点：' + (rv || k.slice(7)));
          }
        });
        var nt = localStorage.getItem('notify:time') || '';
        if (nt) L.push('通知时间：' + nt);
        if (localStorage.getItem('acctCareDismissed') === '1') {
          L.push('留住手账的提醒：已关闭');
        }
      } catch (eN) {}
      return L;
    }
  };
  /* R3446：卡顶一句「她注意到的规律」——近 7 天心情点亮天数 /
   * 连念天数 / 木鱼总数，取最亮的一条，一句封顶。 */
  function _memNote() {
    try {
      var _iso = function (d) {
        return d.getFullYear() + '-' +
          String(d.getMonth() + 1).padStart(2, '0') + '-' +
          String(d.getDate()).padStart(2, '0');
      };
      var lit = 0;
      for (var i = 0; i < 7; i++) {
        var d = new Date(); d.setDate(d.getDate() - i);
        if (_moodDayGet(_iso(d)) !== null) lit++;
      }
      if (lit >= 3) {
        return '这周有 ' + lit + ' 天你点亮了心情小熊。';
      }
      /* R3452（审-P2）：连念口径对齐 _manifestStreak()（今天没
       * 念就从昨天起数）——自写循环在「昨天念过今天没念」时误
       * 判 0 天，和册头显示的连念天数打架。 */
      var ms = 0;
      try { ms = _manifestStreak(); } catch (eMS) {}
      if (ms >= 3) return '咒语你已经连着念了 ' + ms + ' 天。';
      var mt = +(localStorage.getItem('muyu:total') || 0);
      /* R3448（审-P2）：「心越来越静」是替用户下内在判断——改回
       * 只摆事实不评判口径。 */
      if (mt >= 20) return '木鱼敲了 ' + mt + ' 下啦，静静心的事你一直在做。';
    } catch (eN) {}
    return '';
  }
  /* R28-d：记忆卡挪进「我的」视图后，showView 需要从外部触发它——
     函数在 IIFE 里不全局，先挂一个包装（包装只在被调用时才解引用，
     函数声明的提升保证那时 _xmMemRender 已存在）。 */
  window.__xmMemRender = function () { return _xmMemRender(); };
  function _xmMemRender() {
    var _memBx = document.getElementById('memBody');
    if (!_memBx) return;
    /* R74（用户直报「自动忘记/云端备份那些解释不需要」）：记忆卡头部
     * 原本按登录态刷一句存储口径（「本机这份随时能让她忘掉；云端那份
     * 下次同步会跟着覆盖」/「都存在这台设备上…」）——内部实现细节，
     * 对用户零信息量。整段撤掉，头部只留「🧠 小满记得的」。 */
    var html = '', any = false;
    _MEM_GROUPS.forEach(function (g) {
      var s = '';
      try { s = g.sum(); } catch (eGS) { s = '还没有'; }
      var has = !(s === '还没有' || s === '还没填');
      if (has) any = true;
      html += '<div class="mem-row' + (has ? ' has' : '') + '"' +
        ' data-memgroup="' + g.id + '"' +
        (has ? ' role="button" tabindex="0"' +
              ' aria-expanded="false"' +
              ' title="点开看看具体记了什么"' : '') + '>' +
        '<span class="mem-ico" aria-hidden="true"><svg class="ui-icon">' +
        '<use href="' + g.icon + '"/></svg></span>' +
        '<span class="mem-label">' + g.label + '</span>' +
        '<span class="mem-sum">' + esc(s) + '</span>' +
        (has ? '<span class="mem-chev" aria-hidden="true">›</span>' : '') +
        (has ? '<button type="button" class="mem-del" data-g="' + g.id +
               '">忘掉</button>' : '') +
        '</div>';
      /* R73（用户实测 2026-11-18）：摘要只是计数——「愿望 1 个」
       * 「3 段对话」到底装了什么，点开才看得见。明细块跟在行后，
       * 首开时按需渲染（各族 detail() 自己读 localStorage）。 */
      if (has) {
        html += '<div class="mem-detail" hidden data-memd="' + g.id +
          '"></div>';
      }
    });
    if (!any) {
      /* R3448（审-P2）：「用两天」歧读——本意是用（app）两天。 */
      html = '<div class="mem-empty">她还没攒下关于你的事——' +
        '去逛逛，攒两天心事再来看看。</div>';
    } else {
      /* R3446 记忆二层：清单之上给一句「她注意到的规律」——
       * 不是数据陈列，是陪伴感的来源（调研：astrological memory
       * 的差异化=模式识别而非历史罗列）。 */
      var _note = '';
      try { _note = _memNote(); } catch (eNT) {}
      if (_note) {
        html = '<div class="mem-note"><svg class="ui-icon" aria-hidden="true">' +
          '<use href="#i-memory"/></svg><span>她注意到：' + esc(_note) +
          '</span></div>' + html;
      }
    }
    _memBx.innerHTML = html;
    _memBx.querySelectorAll('.mem-del').forEach(function (btn) {
      btn.addEventListener('click', function () {
        if (btn.dataset.armed !== '1') {
          btn.dataset.armed = '1';
          /* R3448（审-P2）：两段式不点明忘掉范围——与全局 wipe
           * 「再点一次：生辰/昵称/记录全清」口径对齐。 */
          btn.textContent = '再点一次忘掉';
          setTimeout(function () {
            if (btn.isConnected) {
              btn.dataset.armed = ''; btn.textContent = '忘掉';
            }
          }, 3000);
          return;
        }
        var gid = btn.dataset.g;
        var g = null;
        _MEM_GROUPS.forEach(function (gg) { if (gg.id === gid) g = gg; });
        if (!g) return;
        /* R3448（审-P1）：分组忘掉与全局 wipe 同口径——世代戳+墓碑
         * 要先落下：不然在途拉回/导入落地把刚忘掉的一族整包复活；
         * memwipe:<gid> 族墓碑给后续导入做「早于忘掉的备份该族不收」。 */
        try { window.__wipeEpoch = (window.__wipeEpoch || 0) + 1; }
        catch (eWE2) {}
        try { localStorage.setItem('wipeAt', String(Date.now())); }
        catch (eWA) {}
        try {
          localStorage.setItem('memwipe:' + gid, String(Date.now()));
        } catch (eMW) {}
        _xmKeys().forEach(function (k) {
          if (g.re.test(k)) {
            try { localStorage.removeItem(k); } catch (eRM) {}
          }
        });
        /* R3448（审-P0）：档案族忘掉只删盘不清 __meSessionMap
         * 内存档——_meGet 回落复活，卡片重渲又把生辰摆回来。
         * 与 ×忘生日（19498）/全局 wipe（23281）同口径收。 */
        if (gid === 'me' || gid === 'rel') {
          try {
            if (window.__meSessionMap) {
              delete window.__meSessionMap.me;
              delete window.__meSessionMap['me:partner'];
            }
          } catch (eMSM2) {}
          /* 表单里已回填的生辰也要清——任一点击提交即复活落盘
           * （与 23294-23310 全局 wipe 同清单）。 */
          try {
            ['year', 'month', 'day', 'hour', 'gender',
             'b_year', 'b_month', 'b_day', 'b_hour', 'b_gender', 'b_nick',
             'th_year', 'th_month', 'th_day', 'th_hour', 'th_gender',
             'rg_year', 'rg_month', 'rg_day', 'rg_gender',
             'hh_a_year', 'hh_a_month', 'hh_a_day', 'hh_a_hour',
             'hh_a_gender', 'hh_a_name',
             'hh_b_year', 'hh_b_month', 'hh_b_day', 'hh_b_hour',
             'hh_b_gender', 'hh_b_name'].forEach(function (_fid) {
              var _f = document.getElementById(_fid);
              if (_f) { try { _f.value = ''; } catch (eFV2) {} }
            });
          } catch (eFF) {}
        }
        /* 聊天组的副本在 sessionStorage——同口径清掉（wipe 清单里
         * chat 族本来就双库收）。 */
        if (gid === 'chat') {
          try {
            var _sr = [];
            for (var i = 0; i < sessionStorage.length; i++) {
              var sk = sessionStorage.key(i);
              /* R3450（审-P1）：「忘掉聊过的天」原先只收记录/sid——
               * 问句原文（塔罗/六爻问过什么）、发起者昵称、去重旗
               * 都是聊天足迹，留着=半忘。与忘掉一切同口径收。 */
              if (sk && (sk.indexOf('chatTranscript') === 0 ||
                  /^(chatSessionId|chatPendingTask|chatClosed|chatBootId|trAskedToday|hhInvite|chatTopicFactDone|chatCardsFactDone|ly:lastq|ly:lastcast|histUnlocked)$/.test(sk) ||
                  sk.indexOf('lastResult:') === 0 ||
                  sk.indexOf('shareBy') === 0)) _sr.push(sk);
            }
            _sr.forEach(function (sk) {
              try { sessionStorage.removeItem(sk); } catch (eSR) {}
            });
            /* _MEM_STORE 兜底面：sessionStorage 被禁时 sid 落内存——
             * 同 tab 内不请掉就还能接回旧会话。 */
            try {
              if (window._MEM_STORE && _MEM_STORE.removeItem) {
                ['chatSessionId', 'chatClosed'].forEach(function (mk) {
                  try { _MEM_STORE.removeItem(mk); } catch (eMK) {}
                });
                /* R3448（审-P1）：隐私模式 transcript 落在 _m 里，
                 * 扫描碰不到——整面清空。 */
                try { _MEM_STORE._m = {}; } catch (eMM) {}
              }
            } catch (eMS) {}
            /* R3448（审-P1）：CHAT_RESUME_FACT 存 transcript 末条
             * 原话——不清，下一条聊天把「已忘掉」的话注进上行。 */
            try { CHAT_RESUME_FACT = ''; } catch (eRF2) {}
          } catch (eSS2) {}
        }
        showToast('这部分已经忘掉啦', 'info');
        _xmMemRender();
      });
    });
    /* R73（用户实测 2026-11-18）：点摘要行（除「忘掉」外整行）→
     * 展开明细。每行渲染时新建绑定（行节点随重渲染换代，不会叠
     * 监听）；键盘 Enter/Space 同效，aria-expanded 同步。 */
    _memBx.querySelectorAll('.mem-row.has').forEach(function (row) {
      var _toggle = function () {
        var gid = row.dataset.memgroup;
        var bx = null;
        try {
          bx = _memBx.querySelector('.mem-detail[data-memd="' + gid + '"]');
        } catch (eQ2) {}
        if (!bx) return;
        var open = !!bx.hidden;
        if (open && bx.dataset.filled !== '1') {
          var lines = [];
          try {
            var fn = _MEM_DETAIL[gid];
            if (fn) lines = fn() || [];
          } catch (eD) { lines = []; }
          bx.innerHTML = lines.length
            ? lines.map(function (l) {
                return '<div class="mem-dline">· ' + esc(l) + '</div>';
              }).join('')
            : '<div class="mem-dline">空的——还没有可看的。</div>';
          bx.dataset.filled = '1';
        }
        bx.hidden = !open;
        row.dataset.open = open ? '1' : '';
        try { row.setAttribute('aria-expanded', open ? 'true' : 'false'); }
        catch (eA2) {}
      };
      row.addEventListener('click', function (ev) {
        if (ev.target && ev.target.closest &&
            ev.target.closest('.mem-del')) return;
        _toggle();
      });
      row.addEventListener('keydown', function (ev) {
        if (ev.key === 'Enter' || ev.key === ' ') {
          ev.preventDefault();
          _toggle();
        }
      });
    });
  }
  /* S6：历史台账分页 + 日期分组。首屏 _PH_PAGE 条按「今天/昨天/
   * 日期」分组插标签；云端按 offset 续拉（list_records 原生支持），
   * 本机镜像行每屏合并重排。状态挂在模块级，供「加载更多」续用。 */
  var _PH_PAGE = 20;
  var _phPgCloud = [];   /* 已拉到的云端条目 */
  var _phPgLocal = [];   /* 镜像里云端没有的行 */
  var _phPgTotal = 0;    /* 云端总条数（API total） */
  /* S6：ts → 分组标签（今天/昨天/M月D日/YYYY年M月D日） */
  function _phDateLabel(ts) {
    var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(ts || ''));
    if (!m) return '';
    var now = new Date();
    var _pad = function (n) { return String(n).padStart(2, '0'); };
    var _dstr = m[1] + '-' + m[2] + '-' + m[3];
    var _today = now.getFullYear() + '-' + _pad(now.getMonth() + 1) + '-' + _pad(now.getDate());
    var _y = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
    var _ystd = _y.getFullYear() + '-' + _pad(_y.getMonth() + 1) + '-' + _pad(_y.getDate());
    if (_dstr === _today) return '今天';
    if (_dstr === _ystd) return '昨天';
    if (m[1] === String(now.getFullYear())) return parseInt(m[2], 10) + '月' + parseInt(m[3], 10) + '日';
    return m[1] + '年' + parseInt(m[2], 10) + '月' + parseInt(m[3], 10) + '日';
  }
  /* S6：单行模板——从原 _rows.map 里原样搬出，分组/分页复用 */
  function _phRowHtml(it, localIds) {
    const ts = _fmtWhen(it.ts);
    const q = it.question ? '<span class="ph-q">问：' + esc(it.question) + '</span>' : '';
    /* R230z（R36-P1-1）：品类徽标——历史不再只收命盘
     * R2349j（R71-P2）：未知 type 不原值上屏（技术字段名出戏）。 */
    const tLabel = _PH_TYPE_LABEL[it.type] || '记录';
    const render = (it.result_summary && it.result_summary.paipan_render) || '';
    var _mir = localIds[String(it.id) + '|' + String(it.ts || '')] ? ' data-mirror="1"' : '';
    return '<div class="ph-item" data-id="' + esc(String(it.id)) + '"' + _mir +
      /* R3200：类型筛选——行元素带 type 供 chip 隐藏过滤 */
      ' data-type="' + esc(it.type || 'bazi') + '">' +
      '<div class="ph-head"><span class="ph-type ph-t-' + esc(it.type || 'bazi') + '">' +
      esc(tLabel) + '</span>' +
      '<span class="ph-name">' + esc(it.name || ('记录 #' + it.id)) + '</span>' +
      '<span class="ph-ts">' + esc(ts) + '</span>' +
      (localIds[String(it.id) + '|' + String(it.ts || '')]
        ? '<span class="ph-type" style="opacity:.7;">这台设备</span>' : '') +
      '</div>' + q +
      '<div class="ph-render">' + esc(render) + '</div>' +
      '<div class="ph-actions"><button type="button" class="ghost ph-open">查看</button>' +
      '<button type="button" class="ghost ph-del">删除</button></div></div>';
  }
  /* S6：分组重绘——标签插在行间（不套容器，类型筛选显隐逻辑不变）。
   * 云端没拉完时尾部挂「加载更多」。 */
  function _phPaintList(listEl, preserveDetail) {
    var _localIds = {};
    _phPgLocal.forEach(function (r) {
      _localIds[String(r.id) + '|' + String(r.ts || '')] = 1;
    });
    var _rows = _phPgCloud.concat(_phPgLocal);
    if (_rows.length !== _phPgCloud.length) {
      _rows.sort(function (a, b) {
        return String(b.ts || '').localeCompare(String(a.ts || ''));
      });
    }
    var _html = '', _last = null;
    _rows.forEach(function (it) {
      var _lb = _phDateLabel(it.ts) || '更早';
      if (_lb !== _last) {
        _html += '<div class="ph-group-label">' + esc(_lb) + '</div>';
        _last = _lb;
      }
      _html += _phRowHtml(it, _localIds);
    });
    if (_phPgCloud.length < _phPgTotal) {
      var _left = _phPgTotal - _phPgCloud.length;
      _html += '<div class="ph-more"><button type="button" class="ghost"' +
        ' id="phMoreBtn">加载更多（还有 ' + _left + ' 条）</button></div>';
    }
    listEl.innerHTML = _html;
    /* R2502：被动刷新保留详情——但若正在读的那条已被别 tab 删掉，
     * 行没了就收详情（留死详情比清屏更糟）。 */
    var detailEl = document.getElementById('historyDetail');
    if (preserveDetail && detailEl && !detailEl.hidden &&
        detailEl.dataset.rid &&
        !listEl.querySelector('.ph-item[data-id="' +
            String(detailEl.dataset.rid).replace(/"/g, '') + '"]')) {
      detailEl.hidden = true; detailEl.innerHTML = '';
      delete detailEl.dataset.rid;
    }
    _phRenderFilter(_rows);   /* R3200：类型筛选 chip 行 */
  }
  /* S6：加载更多——按 offset 续拉一屏云端，合并重排重绘。 */
  document.addEventListener('click', async function (ev) {
    var tg = ev.target;
    if (!tg || tg.id !== 'phMoreBtn') return;
    if (tg.dataset.busy === '1') return;
    tg.dataset.busy = '1';
    var _orig = tg.textContent;
    tg.textContent = '加载中…';
    try {
      var j = await phFetch('/api/paipan/history?limit=' + _PH_PAGE +
        '&offset=' + _phPgCloud.length);
      (j.items || []).forEach(function (it) { _phPgCloud.push(it); });
      if (typeof j.total === 'number') _phPgTotal = j.total;
      _phPaintList(document.getElementById('historyList'), false);
    } catch (e) {
      showToast('下一页没拉到：' + _humanizeErr(e.message), 'warn');
      tg.textContent = _orig;
      tg.dataset.busy = '';
    }
  });
  /* R2502：在途合并 + 详情保留。被动刷新（跨 tab storage 事件、
   * BroadcastChannel 脏标）此前无条件清掉正在读的详情卡；并发调用
   * 也无去重（后到写覆盖先到写）。preserve=true 的路径不动详情，
   * 只在其对应行已消失时才收。 */
  var _PH_LIST_BUSY = false;
  var _PH_LIST_PEND;   /* 待跑的 preserve 意图（undefined=无） */
  /* R33：历史加载/空态组件。骨架只模仿列表形状，不伪造数据；
   * 空态给本地插画、清楚说明和直接出口。 */
  function _phSkeletonHtml() {
    var row = '<div class="ph-skel-row">' +
      '<span class="ph-skel-chip"></span>' +
      '<span class="ph-skel-line w70"></span>' +
      '<span class="ph-skel-line w45"></span>' +
      '<span class="ph-skel-actions"><span class="ph-skel-btn"></span>' +
      '<span class="ph-skel-btn"></span></span></div>';
    return '<div class="ph-skel" aria-hidden="true">' + row + row + row + '</div>';
  }
  function _phEmptyHtml(title, copy, actions) {
    return '<div class="ph-empty ph-empty-card">' +
      '<img class="ph-empty-img" src="/static/cream/cream-icon-history.jpg" alt="" width="72" height="72" loading="lazy" decoding="async" onerror="this.remove()">' +
      '<div class="ph-empty-title">' + esc(title) + '</div>' +
      '<div class="ph-empty-copy">' + esc(copy) + '</div>' +
      (actions ? '<div class="ph-empty-actions">' + actions + '</div>' : '') +
      '</div>';
  }
  function _phEmptyBtn(view, icon, text) {
    return '<button type="button" class="ghost" data-view="' + view + '">' +
      '<svg class="ui-icon" aria-hidden="true"><use href="#' + icon + '"/></svg>' +
      '<span>' + esc(text) + '</span></button>';
  }
  /* R122：纯本机留档列表也走 S6 现代列表——日期分组、类型筛选、
   * data-mirror 行语义与混排路径一致。此前旧 flat 模板没有
   * data-mirror，查看会先撞云端 id、删除也可能误走云端路径。 */
  function _phRenderMirrorList(listEl, m, opt) {
    var rows = _phMirrorRows(m);
    if (!rows.length) return false;
    _phPgCloud = [];
    _phPgTotal = 0;
    _phPgLocal = rows;
    _phPaintList(listEl, false);
    var _title = (opt && opt.title) ||
      ((navigator && navigator.onLine === false)
        ? '离线中，先看这台设备上留着的回看；没打开过的只有摘要'
        : '账号里的记录暂时取不到，先看这台设备上留着的回看' +
          '；没打开过的只有摘要');
    listEl.insertAdjacentHTML('afterbegin',
      '<div class="ph-empty" style="margin-bottom:10px;">' +
      esc(_title) + '</div>');
    return true;
  }

  function _phBindEmptyActions(listEl) {
    listEl.querySelectorAll('[data-view]').forEach(function (_b) {
      _b.addEventListener('click', function () {
        if (typeof showView === 'function') showView(_b.dataset.view);
      });
    });
  }
  async function loadPaipanHistory(preserveDetail) {
    const listEl = document.getElementById('historyList');
    if (!listEl) return;
    if (_PH_LIST_BUSY) {          /* R2502：并发去重——记最新意图补跑 */
      _PH_LIST_PEND = preserveDetail;
      return;
    }
    _PH_LIST_BUSY = true;
    try {
      await _loadPaipanHistoryInner(listEl, preserveDetail);
    } finally {
      _PH_LIST_BUSY = false;
      if (_PH_LIST_PEND !== undefined) {
        var _p = _PH_LIST_PEND;
        _PH_LIST_PEND = undefined;
        loadPaipanHistory(_p);
      }
    }
  }
  async function _loadPaipanHistoryInner(listEl, preserveDetail) {
    const detailEl = document.getElementById('historyDetail');
    if (detailEl && !preserveDetail) {
      detailEl.hidden = true; detailEl.innerHTML = '';
      delete detailEl.dataset.rid;
    }
    /* R26 裁决撤锁后排盘历史不再有锁态分支；记忆卡与工具栏始终
     * 照常渲染，老锁值在模块初始化时一次性清掉。 */
    var _memC = document.getElementById('memoryCard');
    if (_memC) {
      _memC.hidden = false;
      try { _xmMemRender(); } catch (eMM) {}
    }
    var _tb2 = document.querySelector('#view-history .ph-toolbar');
    if (_tb2) _tb2.hidden = false;
    var _hfL = document.getElementById('historyFilter');
    if (_hfL) _hfL.hidden = false;
    listEl.setAttribute('aria-busy', 'true');
    listEl.innerHTML = _phSkeletonHtml();
    try {
      const j = await phFetch('/api/paipan/history?limit=' + _PH_PAGE + '&offset=0');
      /* R2349t（R87-P2-1）：禁用态此前被读成「还没用过」——
       * 「都会收在这里」与永不写的事实矛盾；台账关闭时说真话。 */
      if (j.disabled) {
        listEl.removeAttribute('aria-busy');
        /* R122：服务端不写不查时，CSV 必然 404；不再留死入口。
         * 「保存一份备份」仍保留——它会降级带走浏览器侧数据。 */
        var _heDis = document.getElementById('historyExport');
        if (_heDis) _heDis.hidden = true;
        /* R122：镜像不是“看过就散”的反证，而是用户设备上的合法
         * 本机回看。透明标明位置与控制边界，然后让它真正可用。 */
        if (_phRenderMirrorList(listEl, _phMirrorLoad(), {
          title: '这些回看只留在这台设备上；删掉也只影响这里'
        })) return;
        listEl.innerHTML = _phEmptyHtml(
          '还没有回看',
          '你在这台设备上测过的，会留在这里给你回看；想清掉随时可以删。',
          _phEmptyBtn('home', 'i-sparkle', '去抽今日一签') +
          _phEmptyBtn('taohua', 'i-heart', '测测桃花'));
        _phBindEmptyActions(listEl);
        return;
      }
      /* R2363：云端照常时顺手推镜像（只进不出，老记录自然滚动淘汰）。 */
      var _mm = _phMirrorLoad();
      _phMirrorList(_mm, j.items);
      _phMirrorSave(_mm);
      if (!j.items || !j.items.length) {
        /* R2363（R116-P0-1）：云端空但本机有镜像——这是睡醒清盘后
         * 的「本机留档」态，照旧列出记录并标明出处（不是「还没用过」）。 */
        if (_phRenderMirrorList(listEl, _mm)) {
          listEl.removeAttribute('aria-busy');
          return;
        }
        /* R2350f（R102-P2-11）：空态加行动出口——罗列品类但没一个能点，
         * 新客读完只能自己回首页找。R33 再补插画/分层/本地图标。 */
        listEl.removeAttribute('aria-busy');
        listEl.innerHTML = _phEmptyHtml(
          '还没有占卜记录',
          '命盘、桃花、合婚、塔罗、六爻、起名都会收在这里。',
          /* R2502：view-daily 不存在——showView('daily') 落回首页却把
           * __inView 置真、标题拼成「daily · …」半吊子态。直接链 home。 */
          _phEmptyBtn('home', 'i-sparkle', '去抽今日一签') +
          _phEmptyBtn('taohua', 'i-heart', '测测桃花'));
        _phBindEmptyActions(listEl);
        return;
      }
      /* R2400（R127-P2-7）：云端/本机合渲——镜像里有而本页没有的行
       * （清盘前旧档、翻页窗外旧档）按 ts 归位标「本机留档」；id 撞号
       * 云端为准（同号是否同条在 _phMirrorList 里已裁决）。 */
      var _cloudIds = {};
      /* R2400（R138-P1-2）：复合键去重——同 id 不同 ts 不再互顶。 */
      j.items.forEach(function (it) {
        _cloudIds[String(it.id) + '|' + String(it.ts || '')] = 1;
      });
      /* S6：分页态入模块级——首屏一页，镜像行每屏合并重排。 */
      _phPgCloud = j.items.slice();
      _phPgTotal = (typeof j.total === 'number') ? j.total : _phPgCloud.length;
      _phPgLocal = [];
      Object.keys(_mm.items || {}).forEach(function (k) {
        if (!_cloudIds[k]) {
          var _o = _mm.items[k];
          _phPgLocal.push({ id: _o.id, ts: _o.ts, name: _o.name, type: _o.type,
                            question: _o.question,
                            result_summary: _o.result_summary });
        }
      });
      listEl.removeAttribute('aria-busy');
      _phPaintList(listEl, preserveDetail);
    } catch (e) {
      /* R2400（R127-P1-3）：镜像只补「够不到」不补「不让看」——
       * 断网/5xx 时回退本机留档（与详情、收藏同口径）；401/403
       * 门匙问题走错误态，留档不出。 */
      listEl.removeAttribute('aria-busy');
      if (!(e && (e.status === 401 || e.status === 403)) &&
          _phRenderMirrorList(listEl, _phMirrorLoad())) return;
      listEl.innerHTML = '<div class="ph-empty">加载失败：' + esc(_humanizeErr(e.message)) + '（可点上方『刷新』重试）</div>';
      /* R2343（R58-P2-3）：与全站「错误必 toast」口径一致——被动加载
       * 失败也即时可感。 */
      try { showToast('记录暂时取不到：' + _humanizeErr(e.message), 'warn'); } catch (e0) {}
    }
  }
  document.addEventListener('click', async function (ev) {
    const tg = ev.target;
    if (!tg || !tg.classList) return;
    const item = tg.closest('.ph-item');
    if (item && tg.classList.contains('ph-del')) {
      const id = item.getAttribute('data-id');
      /* R228f：原生 confirm() 与全局 toast 体系不一致——改两段式 inline
       * 确认：首点把按钮武装成「再点一次确认」，3 秒内再点才真删。 */
      if (tg.dataset.armed !== '1') {
        tg.dataset.armed = '1';
        var _origTxt = tg.textContent;
        tg.textContent = '再点一次确认删除';
        /* R233f（R43-P3-19）：聚焦中按钮 textContent 变化读屏多半不重播
         * ——同步 aria-label，武装态可被朗读。 */
        tg.setAttribute('aria-label', '再点一次确认删除');
        tg.classList.add('ph-del-armed');
        setTimeout(function () {
          tg.dataset.armed = '';
          tg.textContent = _origTxt;
          tg.removeAttribute('aria-label');
          tg.classList.remove('ph-del-armed');
        }, 3000);
        return;
      }
      /* R230t（R33-P2-3）：确认后立刻收 armed+在途锁——原先 3s 窗口内
       * 第三点会再发一个 DELETE 撞 404，误报「删除失败」。 */
      tg.dataset.armed = '';
      if (tg.dataset.inflight === '1') return;
      tg.dataset.inflight = '1';
      /* R3362（R3360 审-P1）：镜像行的 id 来自清盘前的旧库——服务端
       * id 重排后该号可能已派给无关新记录，发 DELETE 即误删云端一条。
       * 镜像行只本地摘除，不碰云端。 */
      if (item.dataset.mirror === '1') {
        var _ml = _phMirrorLoad(); _phMirrorDrop(_ml, id); _phMirrorSave(_ml);
        if (item.isConnected) item.remove();
        showToast('这台设备上的留档已删掉', 'info');
        tg.dataset.inflight = '';
        /* R122：纯本机列表里删到最后一行时，不能只剩说明条和
         * 过期筛选计数；走统一刷新回到诚实空态。 */
        loadPaipanHistory();
        return;
      }
      try {
        await phFetch('/api/paipan/history/' + id, { method: 'DELETE' });
        /* R2363：删成功了顺手把镜像里的也摘掉（两边口径一致）。 */
        var _md = _phMirrorLoad(); _phMirrorDrop(_md, id); _phMirrorSave(_md);
        /* R233f（R43-P2-4）：列表重建销毁聚焦钮 → 落回列表容器 */
        loadPaipanHistory().then(function () {
          var _hl = el('historyList');
          if (_hl) { try { _hl.focus(); } catch (ef) {} }
        }, function () {});
        /* R230n续（R23-P3-6）：删除成功广播脏标，其他 tab 同步刷新。 */
        try {
          if (window.BroadcastChannel) {
            var _bc2 = new BroadcastChannel('paipan_history');
            _bc2.postMessage('dirty'); _bc2.close();
          }
        } catch (e2) {}
      }
      /* R228c：错误反馈统一走 toast 体系，不用原生 alert */
      catch (e) {
        /* R2363：404 = 云端已清——视同删成功，把镜像也摘掉、行摘走。 */
        if (/(404|没查到|不存在)/.test(e && e.message || '')) {
          var _md2 = _phMirrorLoad(); _phMirrorDrop(_md2, id); _phMirrorSave(_md2);
          if (item.isConnected) item.remove();
        } else {
          /* R3319-P2：裸 e.message 出屏（「删除失败：Failed to fetch」）
           * ——先过人话化闸。 */
          showToast('删除失败：' + _humanizeErr(e.message), 'error');
        }
      }
      finally { tg.dataset.inflight = '0'; }
      return;
    }
    if (item && tg.classList.contains('ph-open')) {
      const id = item.getAttribute('data-id');
      /* R233k（R45-P2）：连点两条历史并发取详情，后到覆盖先到——
       * 代际号丢弃过期响应（_XZ_GEN 先例）。 */
      var _g = ++_PH_OPEN_GEN;
      var rec;
      /* R2400（R124-P2-2）：点「查看」到详情上屏期间零反馈——
       * 钮忙时态，慢网下不再像没点上。 */
      var _origLabel = tg.textContent;
      tg.textContent = '翻开中…';
      tg.disabled = true;
      if (item.dataset.mirror === '1') {
        /* R122：本机留档行直接读本机详情。此前无论是否镜像行都先按
         * 裸 id 打云端：禁用态必 404/422 白等一次；更糟的是云端 id
         * 重排后同号可能是无关新记录，存在串档风险。 */
        var _mm0 = _phMirrorLoad();
        rec = _phMirrorDetailFor(_mm0, id);
        if (rec) { _phMirrorDetail(_mm0, rec); }
        _phMirrorSave(_mm0);
        if (!rec) {
          if (tg.isConnected) { tg.textContent = _origLabel; tg.disabled = false; }
          showToast('这条只剩摘要，完整内容不在这台设备上了', 'warn');
          return;
        }
      } else try {
        rec = await phFetch('/api/paipan/history/' + id);
        /* R2363：能拿到就推进镜像——打开过的记录清盘后仍可复看。 */
        var _mo = _phMirrorLoad(); _phMirrorDetail(_mo, rec); _phMirrorSave(_mo);
      } catch (e0) {
        /* R2363：云端取不到（404/清盘）→ 读本机镜像详情
         * R2400（R127-P1-2）：同号详情先对 ts——清盘重排后 id 撞号，
         * ts 不符的是串档旧尸，不上屏（_phMirrorDetailFor 顺手摘尸）。 */
        /* R2400（R139-P1-2）：门匙失效 401/403 不走镜像详情——
         * 「过期设备不该再看数据」与列表面同一口径。 */
        if (e0 && (e0.status === 401 || e0.status === 403)) {
          if (tg.isConnected) { tg.textContent = _origLabel; tg.disabled = false; }
          showToast('门匙失效了，重新输口令进门再翻记录', 'warn');
          return;
        }
        var _mmx = _phMirrorLoad();
        rec = _phMirrorDetailFor(_mmx, id);
        if (rec) { _phMirrorDetail(_mmx, rec); }   /* 刷新最近打开序 */
        _phMirrorSave(_mmx);   /* 摘尸/序位变更落盘（同值不写） */
        if (!rec) {
          if (tg.isConnected) { tg.textContent = _origLabel; tg.disabled = false; }
          showToast('账号里这条已经删掉了，这里只剩摘要；以后打开过的内容会留在设备上', 'warn');
          if (/(404|没查到)/.test(e0 && e0.message || '') && item.isConnected) {
            item.remove();
          }
          return;
        }
      }
      if (tg.isConnected) { tg.textContent = _origLabel; tg.disabled = false; }
      try {
        if (_g !== _PH_OPEN_GEN) return;
        const detailEl = document.getElementById('historyDetail');
        /* R230z（R36-P1-1）：按品类回放对应渲染器 */
        var _type = rec.type || 'bazi';
        var _builder = _PH_BUILDERS[_type] || _PH_BUILDERS.bazi;
        if (detailEl && _builder) {
          /* R169：历史详情不是塔罗视图，manifest 可能尚未惰性拉取；
           * 先确保图档目录，再渲染。回看是查证据，不是重新抽牌，
           * 渲染后直接亮正面——此前漏补 flipped，用户只看到牌背。 */
          if (_type === 'tarot' && !TAROT_MANIFEST &&
              typeof _ensureTarotManifest === 'function') {
            try { await _ensureTarotManifest(); } catch (eTM2) {}
          }
          /* 六个 build*Result 渲染器内部全量 esc()，与闸白名单里的
           * buildBaziResult( 同等信任级——间接调用只为按 type 分发 */
          detailEl.innerHTML = _builder(rec.result || {});   // esc-reviewed
          if (_type === 'tarot') {
            detailEl.querySelectorAll('.tarot-card-inner').forEach(function (n) {
              n.classList.add('flipped');
            });
          }
          /* R231d（R37-F16）：复看里的分享钮此前是死钮/缺位——原视图
           * 的 on() 绑定按 id 命中首个元素，复看副本永远点不动；
           * tarot/liuyao 则根本没钮。统一在复看卡顶部补一个真钮，
           * 走存档的 rec.result 直接出海报（内嵌死钮由 CSS 隐藏）。 */
          /* R232a（R40-A6）：复看回显「当时问的是什么/给谁算的」——
           * name/question/ts 一直存着但从前不回显，复看卡光秃秃。 */
          var _meta = [];
          if (rec.name) _meta.push(esc(rec.name));
          if (rec.ts) _meta.push(esc(String(rec.ts).slice(0, 16)));
          if (rec.question) _meta.push('问「' + esc(rec.question) + '」');
          /* R3316（审-P2）：降级留档不上分享钮——只剩摘要行的
           * 记录 rec.result={}，点下去出半空白海报。 */
          var _hasRes = !!(rec.result &&
                           Object.keys(rec.result).length);
          detailEl.insertAdjacentHTML('afterbegin',
            (_meta.length
              ? '<div class="ph-meta">' + _meta.join(' · ') + '</div>' : '') +
            (_hasRes
              ? '<button class="ghost fav-btn ph-share" type="button" ' +
                'id="phShareBtn" title="生成分享图">分享这张图</button>'
              : ''));
          var _psb = detailEl.querySelector('#phShareBtn');
          if (_psb) _psb.addEventListener('click', function () {
            try {
              /* R3353（审-P3）：台账分享海报副标用记录日——出图
               * 日期可追溯到这张记录，不是点开生成那天。 */
              var _rj = Object.assign({}, rec.result || {},
                { _posterDate: String(rec.ts || '').slice(0, 10) });
              var _p = downloadPoster(_rj, _type);
              if (_p && _p.catch) _p.catch(function (e) {
                showToast('分享图生成失败：' +
                  (e && _humanizeErr(e.message) || '稍后再试'), 'warn');
              });
            } catch (e) {
              showToast('分享图生成失败：' +
                (e && _humanizeErr(e.message) || '稍后再试'), 'warn');
            }
          });
          /* R2502：记下详情归属行——被动刷新时按它判定行还在不在。 */
          detailEl.dataset.rid = String(id);
          detailEl.hidden = false;
          detailEl.scrollIntoView({ behavior: _rmBehavior() });
          /* R2506（审-U2）：焦点跟到详情面板——与删除路径结束后
           * historyList.focus() 同纪律（此前焦点停在已滚离的行钮上）。 */
          try { detailEl.focus({ preventScroll: true }); } catch (eF) {}
        }
      } catch (e) {
        showToast('读取失败：' + _humanizeErr(e.message), 'error');
        /* R230k（R23-P3-6）：多标签页里 B 删过的行在 A 仍是陈旧行——
         * 复看撞 404 时顺手把该行摘出列表，不留死入口。 */
        if (/(404|没查到)/.test(e && e.message || '') && item.isConnected) {
          item.remove();
        }
      }
    }
  });
  /* R230n续（R23-P3-6）：跨 tab 脏标监听——别页新建/删除排盘后，
   * 本页历史视图若在展示中就地重载（陈旧行不再留死入口）。 */
  try {
    if (window.BroadcastChannel) {
      var _phBC = new BroadcastChannel('paipan_history');
      _phBC.onmessage = function (e) {
        if (!e || e.data !== 'dirty') return;
        /* R2400（R139-P2-5）：dirty 先于台账落库 ~60ms 广播——
         * 立即重拉读到不含新行的列表。缓 400ms 再拉。 */
        var hv = document.getElementById('view-history');
        if (hv && hv.classList.contains('active')) {
          /* R2502：同 storage 口径——被动刷新保留在读详情。 */
          setTimeout(function () { loadPaipanHistory(true); }, 400);
        }
      };
    }
  } catch (e) {}
  /* R26（用户裁决撤锁）：老用户本机可能还留着 histLock/histUnlocked；
   * 锁功能已撤，残留键一次性清掉，避免旧状态影响台账可读性。 */
  try { localStorage.removeItem('histLock'); } catch (eL) {}
  try { sessionStorage.removeItem('histUnlocked'); } catch (eU) {}
  /* R3372-P2-2：本机「个人数据」键白名单收敛成唯一定义——备份
   * 导出/云备份包/跨账号清扫/拉回 diff/备份导入共用一张表。
   * uiTheme 本就在备份里（THEME_KEY 同键，随账号走），换主
   * 清扫收它是对的——B 拉回自己的主题；wipe 留它是刻意的
   * 「忘掉不翻主题」。voiceMode/chatSessionId 是死键/会话锚，
   * 清扫要收但备份与导入不收。
   * R3420-P0-4：提层到 IIFE——原在 phBind 内 var，同层函数
   * _importBackupText 引用即 ReferenceError，备份文件导入与
   * 云端拉回整链静默全断（catch 出「导到一半」假错）。 */
  var _DATA_RE = /^(checkin:|dailyRevealed:|checkinCeleb:|checkinBuff:|mood:|moodlv:|moodjar:|ritual:|journal:|usage:|rlast:|read:scroll:|me$|me:partner$|hlask$|visits$|visit:first$|udY:|welcomed$|wishbottle$|wishfulfilled$|mantraFav$|installTipDismissed$|ret_tip$|uiTheme$|voiceMode$|chatSessionId$|draft:|chat:topics$|chat:cards$|chat:events$|chatTranscript(:|$)|remind:|notify:time$|returnBannerDismissed$|acctCareDismissed$|futureLetters(:|$)|pilePick:|weeklyLetter:|monthlyLetter:|couple:|shred:|manifest:|mochi:|qian:|ansb:|muyu:|wq:|pattern:seen$|ckms:seen$|anniv:seen:|hugin$|hugout$|hugseen$|tr:hist$|tr:collect:|dday:|es:|esPeakTip$|hwCloseTip$|tqCloseTip$|cyCloseTip$|st:cur$|st:last$|ckY:|ckBest:|mdY:|jrY:|yearlyLetter:|rtY:)/;
  var _NO_BACKUP_RE = /^(voiceMode$|chatSessionId$|draft:)/;
  /* sessionStorage 侧同口径（wipe 与换主清扫共用）——邀请态/
   * 分享归因/聊天会话锚/结果缓存都是跟「这个人」绑的。 */
  var _SDATA_RE = /^(chatSessionId|chatPendingTask|chatTranscript|trAskedToday|hhInvite|shareBy|chatTopicFactDone|chatCardsFactDone|chatBootId|ly:lastq|ly:lastcast|chatClosed|histUnlocked)$|^wishReplyFrom$|^shareBy:|^lastResult:/;
  /* 账号/历史共用的轻量确认层：基础按钮只写动作名，后果在进入
   * 确认层后具体说明。`danger` 标记破坏性主按钮，`focus` 可指定
   * 安全默认焦点（注销确认里聚焦取消）。 */
  function _acctChoice(title, body, actions) {
    return new Promise(function (resolve) {
      var _back = document.createElement('div');
      _back.className = 'acct-choice-back';
      var _box = document.createElement('div');
      _box.className = 'acct-choice';
      _box.setAttribute('role', 'dialog');
      _box.setAttribute('aria-modal', 'true');
      _box.setAttribute('aria-label', title);
      var _h = document.createElement('h3');
      _h.textContent = title;
      var _p = document.createElement('p');
      _p.textContent = body;
      var _bs = document.createElement('div');
      _bs.className = 'acct-choice-btns';
      var _focusIx = 0;
      actions.forEach(function (a, ix) {
        if (a.focus) _focusIx = ix;
        var _b = document.createElement('button');
        _b.type = 'button';
        _b.className = a.danger ? 'danger' : (ix === 0 ? '' : 'ghost');
        _b.textContent = a.label;
        _b.addEventListener('click', function () {
          try { _back.remove(); } catch (eR) {}
          resolve(a.value);
        });
        _bs.appendChild(_b);
      });
      _box.appendChild(_h); _box.appendChild(_p); _box.appendChild(_bs);
      _back.appendChild(_box);
      document.body.appendChild(_back);
      var _fb = _bs.children[_focusIx] || _bs.querySelector('button');
      if (_fb) { try { _fb.focus(); } catch (eF) {} }
    });
  }

  function phBind() {
    const card = document.querySelector('.func-card[data-view="history"]');
    if (card) card.addEventListener('click', function () { setTimeout(loadPaipanHistory, 0); });
    var acctHist = document.getElementById('acctHistoryLink');
    if (acctHist && !acctHist.dataset.bound) {
      acctHist.dataset.bound = '1';
      acctHist.addEventListener('click', function () {
        showView('history');
        setTimeout(loadPaipanHistory, 0);
      });
    }
    /* R26 已裁决撤掉小锁；上方一次性清掉 histLock。DOM、click 绑定
     * 与口令逻辑都不再保留，避免恢复历史壳时把已撤功能带回来。 */
    /* R230t（R33-P3-5/6）：刷新/导出无锁——双击各弹一遍。 */
    var _phLast = { rf: 0, ex: 0 };
    /* R3200：类型筛选 chip——委托在容器上（渲染会重建内部）。 */
    var _hf = document.getElementById('historyFilter');
    if (_hf) _hf.addEventListener('click', function (ev) {
      var c = ev.target.closest && ev.target.closest('.ph-fchip');
      if (!c) return;
      _phTypeFilter = c.getAttribute('data-t') || '';
      _hf.querySelectorAll('.ph-fchip').forEach(function (x) {
        var _on = (x.getAttribute('data-t') || '') === _phTypeFilter;
        x.classList.toggle('on', _on);
        x.setAttribute('aria-pressed', _on ? 'true' : 'false');
      });
      _phApplyFilter();
    });
    const rf = document.getElementById('historyRefresh');
    if (rf) rf.addEventListener('click', function () {
      if (performance.now() - _phLast.rf < 800) return;
      _phLast.rf = performance.now();
      loadPaipanHistory();
    });
    const ex = document.getElementById('historyExport');
    if (ex) ex.addEventListener('click', function () {
      if (performance.now() - _phLast.ex < 1500) return;
      _phLast.ex = performance.now();
      /* R2353（R110-P1-1）：微信/触屏端 window.open(attachment) 静默
       * 丢弃——取回 CSV 文本改走展示式弹层。 */
      if (_exportShowOnly()) {
        fetch('/api/paipan/history/export', { credentials: 'same-origin' })
          .then(function (r) {
            return r.ok ? r.text() : Promise.reject(new Error('csv ' + r.status));
          })
          .then(function (csv) {
            _showTextExportModal('排盘记录备份',
              csv, '点「复制全部」，存到备忘录或文件传输助手；换新设备时再贴回来。');
          })
          .catch(function () {
            showToast('记录暂时取不来，稍后再试试', 'warn');
          });
      } else {
        window.open('/api/paipan/history/export', '_blank');
      }
    });
    /* R231a（R36-P3-3）：手账备份 = 台账全量 JSON + 浏览器侧键
     * （打卡/me 双档/问一嘴足迹/主题/口吻）。换设备一键带走。 */
    /* R3358：bundle 构建抽成共享函数——导出按钮与账号云同步
     * 共用同一份「我的数据」口径。
     * R3420-P0-4：_DATA_RE/_NO_BACKUP_RE/_SDATA_RE 已提层到 IIFE
     * 顶部（phBind 之上）——此域只留引用说明。 */
    async function _buildBackupBundle() {
        /* R2349y（R95-P2-5）：台账禁用态下 export_json 404——此前整个
         * 备份中止，连本机偏好都带不走。降级 records:[] 并明说。 */
        var j;
        var _noLedger = false;
        try {
          j = await phFetch('/api/paipan/history/export_json');
        } catch (eEx) { j = { records: [] }; _noLedger = true; }
        var local = {};
        /* R39-P3-1：dailyRevealed/visits 收进备份白名单——换机不丢
         * 连拆记录与「第 N 次开铺」计数。 */
        /* R232a（R40-R3）：welcomed/installTipDismissed 补进白名单——
         * 换机后不再重见新手引导与安装提示。 */
        /* R2349t（R87-P1-3）：checkinCeleb 里程碑标记/ret_tip 也
         * 进备份——换机后庆典不重弹、提示不重见。 */
        /* R2349y（R95-P3-4）：'me' 前缀过宽会把未来任何 me* 键
         * 扫进备份——精确键与前缀键分开：前缀只留给日期后缀键。 */
        /* R3421-P3-1（审）：旧 _PREF/_EXACT 白名单死代码删——
         * 导出口径已由共享 _DATA_RE/_NO_BACKUP_RE 统一担纲，
         * 两份表留着只会骗后来者修错地方。 */
        for (var i = 0; i < window.localStorage.length; i++) {
          var k = window.localStorage.key(i);
          if (!k) continue;
          /* R3372-P2-2：收敛到共享 _DATA_RE——修一处全链生效；
           * _NO_BACKUP_RE 拦死键/会话锚不进备份。顺带补回
           * chatTranscript 裸键与 remind: 前缀（此前口径漏收）。 */
          var _hit = _DATA_RE.test(k) && !_NO_BACKUP_RE.test(k);
          if (_hit) {
            try { local[k] = window.localStorage.getItem(k); } catch (e) {}
          }
        }
        /* R3265：voiceMode 键下线——只剩 THEME_KEY 需要进备份。 */
        [THEME_KEY].forEach(function (k) {
          try {
            var v = window.localStorage.getItem(k);
            if (v != null) local[k] = v;
          } catch (e) {}
        });
        /* R2349t（R87-P1-3）：favorites（合婚 CP 双方生辰+心水名单）
         * 在服务端表——备份不带它就是「全量带走」名不副实。 */
        var _favs = [];
        try {
          var _pf = await phFetch('/api/user/prefs');
          _favs = (_pf && _pf.favorites) || [];
        } catch (eFv) {}
        /* R2400（R127-P1-4）：云端空/拉不到时拿本机留档兜底——清盘态
         * 点「备份」不该导出一本空账（设备上唯一的副本要带走）。 */
        if (!_favs.length) _favs = _favMirrorLoad();
        /* R2400（R138-P0-2/P1-3）：研究线程/手记此前无出口——清盘
         * 永丢且「忘掉」也不清。备份带线程摘要+每线程轮次。 */
        var _threads = [];
        try {
          /* R2500（R143-P1-3）：limit=500 够到全部线程——此前默认前 50
           * 条，第 51+ 条备份不到。truncated 仍有 200 帽外残余但已限窄。 */
          var _tl = await api('/api/threads?status=all&limit=500',
                              { silent: true });
          var _tlArr = (_tl && _tl.threads) || [];
          for (var _ti = 0; _ti < _tlArr.length; _ti++) {
            try {
              var _td = await api('/api/threads/' +
                                  encodeURIComponent(_tlArr[_ti].id),
                                  { silent: true });
              /* R2500（R143-P1-2/D2）：claims/手记入包——此前只带 turns
               * 清盘恢复后手记原文永丢。 */
              _threads.push({ id: _tlArr[_ti].id, topic: _tlArr[_ti].topic,
                              status: _tlArr[_ti].status,
                              opened_at: _tlArr[_ti].opened_at,
                              updated_at: _tlArr[_ti].updated_at,
                              turns: (_td && _td.turns) || [],
                              claims: (_td && _td.claims) || [] });
            } catch (eTd) {}
          }
        } catch (eTl) {}
        /* R3339（审-中）：云端空/拉不到时线程也拿本机留档顶——
         * 题头能带走（turns/claims 云端已清带不走）。 */
        if (!_threads.length) {
          try {
            /* R3369（审-P2-3）：镜像壳题头进包会占 (topic, opened_at)
             * 去重键把后来带真内容的备份顶掉——服务端虽已做补内容
             * 合并，壳行仍标 shell:true 明示「没料」。 */
            _threads = (_thrMirrorLoad().items || []).map(function (x) {
              return { id: x.id, topic: x.topic, status: x.status,
                       opened_at: x.opened_at, updated_at: x.updated_at,
                       turns: [], claims: [], shell: true };
            });
          } catch (eTM) {}
        }
        /* R3369（审-P1-3）：孤儿手记（删过线程留下的研究笔记）
         * 此前备份根本不带——清盘永丢。打包带走。 */
        var _orphans = [];
        try {
          var _ocl = await api('/api/claims?orphaned=true&limit=200',
                               { silent: true });
          _orphans = (_ocl && _ocl.claims) || [];
        } catch (eOc) {}
        var _recsOut = j.records || [];
        if (!_recsOut.length) {
          var _mmB = _phMirrorLoad();
          var _seen = {};
          _recsOut = Object.keys(_mmB.details).map(function (k) {
            _seen[k] = 1; return _mmB.details[k];
          });
          /* R2500（R143-P1-1）：镜像 items 只有摘要行（无 req/result）
           * ——空壳进包落库后 (ts,name,type) 去重键被占，之后带真内容
           * 的备份对该条永远 skip。只收有内容的行。 */
          Object.keys(_mmB.items).forEach(function (k) {
            var _it = _mmB.items[k];
            var _hasBody = _it && (_it.req || _it.result) &&
              (Object.keys(_it.req || {}).length ||
               Object.keys(_it.result || {}).length);
            if (!_seen[k] && _hasBody) _recsOut.push(_it);
          });
          _recsOut.sort(function (a, b) {
            return String(b.ts || '').localeCompare(String(a.ts || ''));
          });
        }
        var bundle = { app: '小满的解忧铺', kind: 'backup', version: 1,
                       exported_at: j.exported_at || new Date().toISOString(),
                       browser: local, records: _recsOut,
                       favorites: _favs, threads: _threads,
                       orphan_claims: _orphans,
                       _noLedger: _noLedger };
        return bundle;
    }
    var _exj = document.getElementById('historyExportJson');
    if (_exj) _exj.addEventListener('click', async function () {
      try {
        var bundle = await _buildBackupBundle();
        var _noLedger = !!bundle._noLedger;
        delete bundle._noLedger;
        var _recsOut = bundle.records || [];
        var _favs = bundle.favorites || [];
        var _threads = bundle.threads || [];
        /* R2353（R110-P1-1）：触屏/微信里 blob a[download] 静默丢弃
         * 还误报「已下载」——改展示式弹层+复制。 */
        if (_exportShowOnly()) {
          _showTextExportModal('我的手账备份',
            JSON.stringify(bundle, null, 2),
            '点「复制全部」，存到备忘录或文件传输助手；换新设备时再贴回来。' +
            /* R3329（审-P3）：点名未来信——信在备份里，不点名用户
             * 可能不知道带到了。 */
            '里面有生辰、昵称、心情、愿望和未来信，建议收在只有你能看到的地方。');
          return;
        }
        var blob = new Blob([JSON.stringify(bundle, null, 2)],
                            { type: 'application/json' });
        var a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        /* R2349k（R72-B6）：toISOString 是 UTC 日——东八区 0-8 点导出的
         * 文件名会写昨天。本地日用 sv 语法的 toLocaleDateString。 */
        a.download = '小满-手账备份-' +
          new Date().toLocaleDateString('sv') + '.json';
        a.click();
        setTimeout(function () { URL.revokeObjectURL(a.href); }, 3000);
        /* R2349y（R95-P2-4）：备份含明文生辰/昵称/提问——
         * toast 明说让用户存的时候留心。 */
        /* R3345（审-低）：favorites/threads 实际入包却不点名——
         * 用户不知道带走了什么。各段计数明示。 */
        showToast((_noLedger && !_recsOut.length
          ? '这次只保存了偏好'
          : '备份已保存：' + _recsOut.length + ' 条记录' +
            (_favs.length ? '、' + _favs.length + ' 条收藏' : '') +
            (_threads.length ? '、' + _threads.length + ' 条研究记录' : '') +
            '，偏好也一起存上了') +
          '；里面有生辰、心情、愿望和未来信，建议收在只有你能看到的地方。', 'info');
      } catch (e) {
        showToast('备份失败：' + _humanizeErr(e.message), 'error');
      }
    });
    /* R2345（R63-P1-3）/R148：注销仍是主动确认后清：
     * ① localStorage 个人键（me/me:partner/hlask/checkin:前缀/
     *   dailyRevealed:前缀/visits/welcomed + 孤儿 chatSessionId 等）；
     * ② 服务端 paipan_history 台账整表。主题/口吻偏好保留。
     * 基础按钮不再常驻解释；具体后果只出现在确认层。 */
    var _hw = document.getElementById('historyWipe');
    if (_hw) _hw.addEventListener('click', async function () {
      if (_hw.dataset.inflight === '1') return;
      var _wipeName = '';
      try {
        var _cj0 = JSON.parse(localStorage.getItem('xmaccount') || 'null');
        if (_cj0 && _cj0.n) _wipeName = String(_cj0.n);
      } catch (eWN) {}
      var _yes = await _acctChoice(
        _wipeName ? ('注销“' + _wipeName + '”的账户？') : '注销账户？',
        '账户和这台设备上的手账都会删掉，不能恢复。',
        [{ label: '注销账户', value: 'yes', danger: true },
         { label: '取消', value: '', focus: true }]
      );
      if (_yes !== 'yes') return;
      _hw.dataset.inflight = '1';
      /* R31-A：抓凭据——下面本地清扫会连 xmaccount 一并删，而云端
         备份也必须删：不清它，重新登录时 _pull() 会把整份 139KB
         原样拖回来，档案/心事/打卡全部复活，「忘掉我的数据」成了
         假承诺（用户实测复现：wipe 后重登，me 键复活）。 */
      /* R31-A2：不调 _creds()——它在账号 IIFE 里，本处理器在 phBind
         IIFE，跨 IIFE 调用抛 ReferenceError 被 try 吞掉，_cW 恒为
         null，云端备份根本没删（实测复活仍在）。直接读 localStorage：
              凭据结构就是 {n,p}，没有别的封装。 */
      var _cW = null;
      try {
        var _cj = JSON.parse(localStorage.getItem("xmaccount") || "null");
        if (_cj && _cj.n && _cj.p) _cW = _cj;
      } catch (eCW) {}
      var _done = function (serverOk) {
        _hw.dataset.inflight = '';
        /* R3421-P1-2（审）：在途 pull 撞上 wipe——拉回包落地会
         * 把刚清掉的键整批复活（快照比对拦不住「wipe 完成才到」）。
         * 世代戳 +1，在途导入/拉回落地前比对即弃包。 */
        try { window.__wipeEpoch = (window.__wipeEpoch || 0) + 1; }
        catch (eWE) {}
        try {
          var _rm = [];
          for (var i = 0; i < localStorage.length; i++) {
            var k = localStorage.key(i);
            /* R2349（R65-P2-4）：checkinCeleb:*（里程碑已弹标记）此前
           * 游离在清除清单外——一起收。 */
          /* R2508（审-P2-1）：wishbottle（许愿瓶自由文本）此前游离在
           * 清除清单外——「忘掉我的数据」后愿望仍幸存重渲，隐私破洞。 */
          /* R3339（审-低）：installTipDismissed/ret_tip/voiceMode（死键
           * 可被旧备份导回）此前游离在清除清单外——实测 wipe 后残留。 */
          /* R3350：mantraFav（咒语册句子）也是个人化数据，「忘掉我的
           * 数据」一起收——与 wishfulfilled 同族口径。 */
          if (k && (/^(me(:partner)?|hlask|visits|visit:first|welcomed|wishbottle|wishfulfilled|mantraFav|chatSessionId|chat:topics|chat:cards|chat:events|mood:lv|notify:time|returnBannerDismissed|paipan_mirror_v1|paipan_mirror_del_v1|favorites_mirror_v1|threads_seen_v1|threads_mirror_v1|installTipDismissed|ret_tip|voiceMode|acctCareDismissed)$/
                .test(k) || k.indexOf('paipan_mirror_v1:') === 0 ||
                k.indexOf('paipan_mirror_del_v1:') === 0 ||
                k.indexOf('remind:') === 0 ||
                /* R3339（审-中）：transcript 改 sid 命名空间后裸名匹配
                 * 漏收 chatTranscript:<sid>/:lastsid——前缀全覆盖。 */
                k.indexOf('chatTranscript') === 0 ||
                k.indexOf('checkin:') === 0 ||
                k.indexOf('checkinBuff:') === 0 ||
                k.indexOf('dailyRevealed:') === 0 ||
                k.indexOf('checkinCeleb:') === 0 ||
                /* R3260：R1-R7 新增键——心情历（mood:<date>/moodlv:<date>）
                 * 与使用足迹（usage:*）此前游离在清除清单外，
                 * 「忘掉我的数据」后幸存=隐私破洞。 */
                k.indexOf('mood:') === 0 ||
                k.indexOf('moodlv:') === 0 ||
                /* R3262（R17）：心情罐子解锁表也是个人化数据，一起清。 */
                k.indexOf('moodjar:') === 0 ||
                /* R3264（R32）：今日仪式记录也是个人足迹，一起清。 */
                k.indexOf('ritual:') === 0 ||
                /* R3264（R33）：今日小确幸也是个人足迹，一起清。 */
                k.indexOf('journal:') === 0 ||
                /* R3264（R52）：古籍阅读进度记忆 */
                k.indexOf('read:scroll:') === 0 ||
                k.indexOf('usage:') === 0 ||
                k.indexOf('rlast:') === 0 ||
                /* R3325：未来信+每日选堆也是个人足迹 */
                /* R3336（审-中）：futureLetters:corrupt 救援备份键
                 * 同族收掉——「忘掉」后信件原文不得残留。 */
                k.indexOf('futureLetters') === 0 ||
                k.indexOf('pilePick:') === 0 ||
                /* R3329（审-P3）：周/月信已弹标不收 wipe——「忘掉」
                 * 后信卡复弹。 */
                k.indexOf('weeklyLetter:') === 0 ||
                k.indexOf('monthlyLetter:') === 0 ||
                /* R3335：碎念件数也是足迹 */
                k.indexOf('shred:') === 0 ||
                /* R3343：couple:shared 内嵌规范生日串（PII）+ 同步
                 * 时间戳——「忘掉我的数据」必须收。 */
                k.indexOf('couple:') === 0 ||
                /* R3358：轻账号凭据也是个人数据——「忘掉」要登出。 */
                k.indexOf('xmaccount') === 0 ||
                /* R3389（审-高）：默契挑战（昵称+答题记录+默契榜）、
                 * 每日一签、显化打卡三族个人足迹此前漏出 wipe 清单
                 * ——「忘掉我的数据」后幸存=隐私破洞，收。 */
                k.indexOf('mochi:') === 0 ||
                k.indexOf('qian:') === 0 ||
                k.indexOf('manifest:') === 0 ||
                /* R3394：答案之书问句/翻页足迹属个人数据——wipe 收。 */
                k.indexOf('ansb:') === 0 ||
                /* R3424：敲敲木鱼计数/天数足迹属个人数据——wipe 收。 */
                k.indexOf('muyu:') === 0 ||
                /* R4945：未发送草稿也是个人心事——「忘掉」必须收。 */
                k.indexOf('draft:') === 0 ||
                /* R3448（审-P1）：memwipe:<gid> 族墓碑——全清时一并
                 * 收走，不然全 wipe 后拉回仍被墓碑拦（墓碑本机键不进
                 * 备份白名单，天然不跟机走）。 */
                k.indexOf('memwipe:') === 0 ||
                /* R3557（审-P1）：wq: 功课章/ckms:seen 称号档/
                 * pattern:seen 小规律标记——三族都已进备份白名单
                 * 却漏出 wipe 清单，「忘掉我的数据」后成就足迹
                 * 幸存=同款隐私破洞。 */
                k.indexOf('wq:') === 0 ||
                k === 'ckms:seen' ||
                k === 'pattern:seen' ||
                /* R3576：攒下的好运计数/链签名同收（足迹件）。 */
                k === 'hugin' || k === 'hugout' ||
                k === 'hugseen' ||
                /* R3606：牌的记性日志同收（足迹件）。 */
                k === 'tr:hist' ||
                /* R120：塔罗永久收集账本同收（足迹/收藏件）。 */
                k.indexOf('tr:collect:') === 0 ||
                /* R3612：相识纪念已贺标同收（足迹件）。 */
                k.indexOf('anniv:seen:') === 0 ||
                /* R3618：目标日名/日两键同收（足迹件）。 */
                k.indexOf('dday:') === 0 ||
                /* R3634/R3635：es: 能量分落键+峰值提醒旗同收（足迹件）。 */
                k.indexOf('es:') === 0 || k === 'esPeakTip' ||
                /* R3836：桃花/福签收官旗同收。 */
                k === 'hwCloseTip' || k === 'tqCloseTip' ||
                k === 'cyCloseTip' ||
                /* R3756：连签/年汇总/年信旗同收（足迹件）。 */
                k === 'st:cur' || k === 'st:last' ||
                k.indexOf('udY:') === 0 ||
                k.indexOf('rtY:') === 0 ||
                k.indexOf('ckY:') === 0 || k.indexOf('ckBest:') === 0 ||
                k.indexOf('mdY:') === 0 || k.indexOf('jrY:') === 0 ||
                k.indexOf('yearlyLetter:') === 0 ||
                /* R3421-P1-1（审）：历史小锁 PIN 哈希是安全件——「忘掉
                 * 我的数据」承诺「忘了可以重设」，不收=假承诺；同时
                 * 从备份白名单除名（PIN 明文哈希不落盘/不被伪造备份
                 * 种植）。 */
                k === 'histLock')) _rm.push(k);
          }
          _rm.forEach(function (k) { localStorage.removeItem(k); });
          /* R2349q（R82-P1-3）：chatSessionId/chatTranscript/lastResult:*
           * 在 sessionStorage——wipe 只扫 localStorage 时聊天数据全幸存。
           * 连同活跃会话快照一起清。 */
          /* R2349y（R95-P2-2）：shareBy/shareBy:done 留着的是「发起人
           * 昵称」——他人昵称属个人信息，一起清。 */
          var _sr = [];
          for (var j2 = 0; j2 < sessionStorage.length; j2++) {
            var sk = sessionStorage.key(j2);
            /* R3261（R15）：ly:lastq/ly:lastcast 存的是六爻问句原文
             * ——「忘掉我的数据」后问题幸存=隐私破洞，收进清单；
             * chatBootId 一并清（重启失忆一致性）。 */
            /* R3339（审-低）：chatClosed 独漏——同类键全收了它不收，
             * 「开新话题」残留跨「忘掉」幸存。 */
            if (sk && (/^(chatSessionId|chatPendingTask|chatTranscript|trAskedToday|hhInvite|shareBy|shareBy:done|chatTopicFactDone|chatCardsFactDone|chatBootId|ly:lastq|ly:lastcast|chatClosed|histUnlocked)$/
                .test(sk) || sk.indexOf('shareBy:') === 0 ||
                sk.indexOf('lastResult:') === 0)) _sr.push(sk);
          }
          _sr.forEach(function (k) { sessionStorage.removeItem(k); });
        } catch (e) {}
        /* R2349y（R95-P1-2）：sessionStorage 被禁时聊天 sid/记录落
         * 页内存 _MEM_STORE——上面那轮遍历碰不到它，wipe 后同 tab
         * 继续聊会接回服务端旧 sid（含昵称/生辰 facts）——「忘掉」
         * 破洞。内存面一并清。 */
        try { _MEM_STORE._m = {}; } catch (eM) {}
        /* R2349y（R95-P2-2）：分享者昵称/邀请发起人/上次日签的
         * 内存态同样要清。 */
        try { window.__shareBy = ''; } catch (eSB) {}
        try { window.__hhInviteBy = ''; } catch (eHI) {}
        try { window.__lastDaily = null; } catch (eLD) {}
        /* R3339（审-高）：__meSessionMap 是会话内存档（隐私模式回落面）
         * ——wipe 不清它，_meGet 立刻把已删生辰返给档案条/_chatFacts，
         * 「忘掉一切」同会话内形同虚设（实测 hidden=false 复活）。 */
        try { window.__meSessionMap = {}; } catch (eMSM) {}
        /* R3339（审-中）：已擦问句会在下一条聊天以「她上次来聊过」
         * 注入——wipe 不落这股内存态，旧问句跨「忘掉」进 LLM 请求。 */
        try { CHAT_RESUME_FACT = ''; } catch (eRF) {}
        /* R3339（审-中）：邀请/话题内存态越「忘掉」仍生效——
         * hehun 受邀位判定与待办话题一并置空。 */
        try { window.__shareFromView = null; } catch (eFV) {}
        try { window.__hhInviteMode = null; } catch (eIM) {}
        try { window.__chatPendingEvt = null; } catch (ePE) {}
        /* R2349t（R87-P1-2）：wipe 复活封堵——只清存储键不够：
         * ① 各表单里已回填的生辰还在，任一点击就把档案写回；
         * ② LAST_RESULT/CHAT_LAST_FACTS 内存态还带已删上下文；
         * ③ _trAsked 内存集不清。一并收口。 */
        try {
          ['year', 'month', 'day', 'hour', 'gender',
           'b_year', 'b_month', 'b_day', 'b_hour', 'b_gender', 'b_nick',
           'th_year', 'th_month', 'th_day', 'th_hour', 'th_gender',
           'rg_year', 'rg_month', 'rg_day', 'rg_gender',
           'hh_a_year', 'hh_a_month', 'hh_a_day', 'hh_a_hour',
           'hh_a_gender', 'hh_a_name',
           'hh_b_year', 'hh_b_month', 'hh_b_day', 'hh_b_hour',
           'hh_b_gender', 'hh_b_name'].forEach(function (_fid) {
            var _f = document.getElementById(_fid);
            /* R2349y（R95-P2-3）：手输的生日（input 事件即删
             * data-me 标记）、邀请链字段（data-invite）此前漏清——
             * wipe 语义是「忘掉」全部个人字段，不是只清回填的。 */
            if (_f) {
              _f.value = '';
              delete _f.dataset.me;
              delete _f.dataset.invite;
              delete _f.dataset.touched;
            }
          });
        } catch (e2a) {}
        /* R2349y（R95-P3-6）：聊天侧栏气泡同 tab 还挂着旧对话——
         * 顺手清 DOM（存储已清，纯观感一致）。 */
        try {
          var _cf = document.getElementById('chatFlow');
          if (_cf) _cf.innerHTML = '';
          /* R27：工具详情在聊过天后会持久挂在输入区上方；wipe 只清
           * chatFlow 会让生日/记忆事实继续残留在 DOM。连宿主一起清，
           * 再重建无档案通用空态。 */
          document.querySelectorAll('#chatTools,.chat-empty').forEach(function (_cn) {
            _cn.remove();
          });
          _chatEmptyRebuild();
        } catch (eCF) {}
        try { LAST_RESULT = {}; } catch (e2b) {}
        try { if (typeof CHAT_LAST_FACTS !== 'undefined') CHAT_LAST_FACTS = []; } catch (e2c) {}
        try { _trAsked = null; } catch (e2d) {}
        try { sessionStorage.removeItem('chatBootId'); } catch (e2e) {}
        try { renderCheckin(todayIso()); } catch (e2f) {}
        try { _renderMeStrip(); } catch (e2) {}
        /* R3358：wipe 已收 xmaccount 凭据——账号卡回到未登录态。 */
        try { if (window.__acctRender) window.__acctRender(); } catch (eAR) {}
        /* R3328（审-低）：loadPaipanHistory 重渲会顺手重建
         * paipan_mirror_v1 空镜像——「忘掉」后连镜像壳也不留，
         * 重渲落定后再擦一遍镜像键。 */
        try {
          var _pr = loadPaipanHistory();
          if (_pr && _pr.then) _pr.then(function () {
            /* R7：分账号键也要二次清——只擦旧全局名会留 owner 后缀尸。 */
            try { _phMirrorClear(); } catch (e) {}
          }, function () {});
        } catch (e3) {}
        /* R2349y（R95-P1-3/P3-9）：写完才落 wipeAt 墓碑（先写会被
         * 上面的清扫误删）——其他 tab 收到事件自清表单/会话态；
         * 台账 dirty 广播让其他 tab 的历史列表就地刷新。 */
        try { localStorage.setItem('wipeAt', String(Date.now())); } catch (eWA) {}
        try {
          if (window.BroadcastChannel) {
            new BroadcastChannel('paipan_history').postMessage('dirty');
          }
        } catch (eBC) {}
        showToast(serverOk
          ? '账号已经注销，这台设备上的手账也清掉了'
          : '这台设备上的手账已清掉，账号那边暂时没连上；联网后再试一次', serverOk ? 'info' : 'warn');
      };
      /* R2349（R65-P1-2）：收藏表（合婚CP/心水名单）含双方生辰+昵称，
       * 「忘掉我的数据」承诺必须覆盖——与台账一起清。
       * R2400（R138-P1-3）：研究线程/手记（knowledge.db）此前无删除
       * 路径——点「忘掉」后还残留在服务端。逐条 DELETE 一并清。 */
      /* R2500（R143-P1-3/P2-4）：改调全清端点——逐条 DELETE 只够到前
       * 50 条（51+ 连全部 turn 留库）且 derived claims 原文不清；
       * 「忘掉」语义必须覆盖整表。 */
      var _threadsDel = api('/api/threads', { method: 'DELETE', silent: true })
        .catch(function () {});
      /* R3339（审-低）：user_prefs 表（recent/死写端点攒的键）也在
       * 「忘掉」面里——theme 后端刻意保留。 */
      var _prefsDel = api('/api/user/prefs', { method: 'DELETE', silent: true })
        .catch(function () {});
      Promise.all([
        phFetch('/api/paipan/history', { method: 'DELETE' }),
        phFetch('/api/favorites', { method: 'DELETE' }),
        _threadsDel,
        _prefsDel,
        /* R31-A：账号注销（连云端备份）放最后——四表清完再销，
           中途失败也至少本机和服务端台账已经干净了。 */
        (_cW ? postJSON('/api/account/delete', {
          nickname: _cW.n, passcode: _cW.p }, { silent: true })
         : Promise.resolve(null))
      ]).then(function () { _phMirrorClear(); _favMirrorClear(); _favListInvalidate(); _done(true); })
        /* R2400（R127-P2-1）：云端没连上时本机镜像也一并清（_done
         * 里的键扫描已收镜像键）——不然「本机档案清了」是假的。 */
        .catch(function () { _phMirrorClear(); _favMirrorClear(); _done(false); });
    });
    /* R3358：轻账号（昵称+口令码）。凭据存 xmaccount={n,p}——口令码
     * 即登录钥匙，6 位码明文存本机是轻账号的通行口径（不是银行密
     * 码）；「忘掉我的数据」连它一起清（wipe 正则已收）。 */
    var _acctCard = document.getElementById('accountCard');
    if (_acctCard) (function () {
      var _KEY = 'xmaccount';
      var _SYNC_KEY = 'xmaccount:lastsync';
      /* R3363-P2-10：拉回也留个戳——「上次同步」只记上传会让
       * 刚拉回的用户以为自己没拉上。 */
      var _PULL_KEY = 'xmaccount:lastpull';
      /* R3363-P1-7：本机数据的「上一任主人」——登 A 号登 B 号时
       * 残留私密键会混进 B 的备份推上云，靠它判要不要先清扫。 */
      var _OWNER_KEY = 'xmaccount:owner';
      /* R3363-P1-8：设备戳打进备份包——拉回时发现包是别的设备
       * 最近传的，能提醒「另一台设备有更新」。 */
      var _DEV_KEY = 'xmaccount:dev';
      var _PEND_KEY = 'xmaccount:pending';
      /* R3372-P2-1：云端备份的 updated_at 戳——push 带上做乐观
       * 并发前置，另一台设备先推过就拒写回来提示先拉回。 */
      var _CLOUDTS_KEY = 'xmaccount:cloudts';
      /* R3363-P1-2/P1-7：备份白名单键族——拉回快照 diff 与
       * 跨账号清扫共用同一张口径表（与导入白名单同族）。 */
      /* R3372-P2-2：_DATA_RE 已上移到 phBind 顶（共享唯一定义）——
       * 本 IIFE 直接引用外层变量，不再另存一份。 */
      function _dataKeys() {
        var _ks = [];
        try {
          for (var _i = 0; _i < localStorage.length; _i++) {
            var _k = localStorage.key(_i);
            if (_k && _DATA_RE.test(_k)) _ks.push(_k);
          }
        } catch (e) {}
        return _ks;
      }
      function _devId() {
        var _dv = '';
        try {
          _dv = localStorage.getItem(_DEV_KEY) || '';
          if (!_dv) {
            _dv = Math.random().toString(36).slice(2, 10);
            localStorage.setItem(_DEV_KEY, _dv);
          }
        } catch (e) {}
        return _dv;
      }
      function _clearAccountKeys() {
        /* R3363-P2-13：threads_seen_v1 已读标记也是跟账号走的——
         * 切号后沿用上任的已读=串味，收进清除面。 */
        [_SYNC_KEY, _PULL_KEY, _PEND_KEY, _CLOUDTS_KEY,
         'paipan_mirror_v1', 'paipan_mirror_del_v1',
         'favorites_mirror_v1', 'threads_mirror_v1',
         'threads_seen_v1'].forEach(function (mk) {
          try { localStorage.removeItem(mk); } catch (e) {}
        });
        /* R7：数组里的旧全局名只是历史兼容；真正按账号隔离的
         * paipan_mirror_v1:<owner> / del:<owner> 必须整族清扫。 */
        try { _phMirrorClear(); } catch (ePM) {}
      }
      function _resetPersonalSurface() {
        /* R10（第十轮审-P0）：storage 清掉只完成一半——同一 tab 里
         * 上一任的气泡、结果卡、表单原句与内存事实还挂在 DOM/闭包。
         * 换主必须把这些“看得见的档案”一并复位；不做整页 reload，
         * 也不能碰新账号刚输入的 acctNick/acctPass。 */
        try {
          Object.keys(RESULT_GEN).forEach(function (k) { RESULT_GEN[k]++; });
          Object.keys(AI_PENDING).forEach(function (k) { delete AI_PENDING[k]; });
        } catch (eAI) {}
        try { LAST_RESULT = {}; } catch (eLR) {}
        try { CHAT_LAST_FACTS = []; } catch (eCF) {}
        try { _CHAT_SEND_COUNT = 0; } catch (eSC) {}
        try { CHAT_RESUME_FACT = ''; } catch (eRF) {}
        try { _trAsked = null; } catch (eTA) {}
        try { window.__meSessionMap = {}; } catch (eMS) {}
        try { window.__shareFromView = null; } catch (eSF) {}
        try { window.__hhInviteMode = null; } catch (eIM) {}
        try { window.__chatPendingEvt = null; } catch (ePE) {}
        try {
          var _cf = document.getElementById('chatFlow');
          if (_cf) _cf.innerHTML = '';
          /* chatEmpty 本身也会按上一任档案/记忆做个性化；R27 后工具
           * 详情还可能持久挂在输入区上方。只清气泡会把“她记得…”留在
           * 欢迎层/工具宿主。整层重建为通用空态。 */
          document.querySelectorAll('#chatTools,.chat-empty').forEach(function (_ce) {
            _ce.remove();
          });
          _chatEmptyRebuild();
        } catch (eCH) {}
        try {
          ['result', 'lyResult', 'hlResult', 'qmResult', 'thResult',
           'dmResult', 'orResult', 'trResult', 'rgResult', 'hhResult',
           'birthResult', 'xzmResult', 'xzResult'].forEach(function (_id) {
            var _box = document.getElementById(_id);
            if (_box) _box.innerHTML =
              '<div class="ph-empty">换人啦——重新测一张，就是新主人的结果～</div>';
          });
        } catch (eRS) {}
        try {
          ['year', 'month', 'day', 'hour', 'minute', 'question', 'location',
           'gender', 'calendar_type', 'lunar_leap', 'ask_date', 'ask_hour',
           'range_start', 'range_end', 'range_hour',
           'b_year', 'b_month', 'b_day', 'b_hour', 'b_gender', 'b_nick',
           'b_cal', 'b_leap',
           'th_year', 'th_month', 'th_day', 'th_hour', 'th_gender',
           'th_cal', 'th_leap',
           'hh_a_year', 'hh_a_month', 'hh_a_day', 'hh_a_hour',
           'hh_a_gender', 'hh_a_name', 'hh_a_cal', 'hh_a_leap',
           'hh_b_year', 'hh_b_month', 'hh_b_day', 'hh_b_hour',
           'hh_b_gender', 'hh_b_name', 'hh_b_cal', 'hh_b_leap',
           'hh_question',
           'rg_year', 'rg_month', 'rg_day', 'rg_gender',
           'ly_year', 'ly_month', 'ly_day', 'ly_hour', 'ly_question',
           'ly_seed',
           'qm_surname', 'qm_year', 'qm_month', 'qm_day', 'qm_hour',
           'qm_gender', 'qm_cal', 'qm_leap', 'qm_avoid',
           'tr_question', 'tr_seed', 'dm_text', 'orText',
           'chatInput', 'hlAskInput'].forEach(function (_fid) {
            var _f = document.getElementById(_fid);
            if (_f) {
              if (_f.type === 'checkbox') _f.checked = false;
              else _f.value = '';
              delete _f.dataset.me;
              delete _f.dataset.invite;
              delete _f.dataset.touched;
              _clearFieldError(_f);
            }
          });
          /* select 回到出厂首项：上一任的选择不残留，表单默认值也与
           * 首次进站的既有口径一致（性别显式选择问题另轮专项处理）。 */
          ['gender', 'calendar_type', 'b_gender', 'b_cal', 'th_gender',
           'th_cal', 'hh_a_gender', 'hh_a_cal', 'hh_b_gender', 'hh_b_cal',
           'qm_gender', 'qm_cal', 'ly_method', 'tr_spread', 'tr_n',
           'xzm_rel'].forEach(function (_fid) {
            var _s = document.getElementById(_fid);
            if (_s && _s.tagName === 'SELECT') _s.selectedIndex = 0;
          });
          var _dailyAskNode = document.getElementById('dailyAsk');
          if (_dailyAskNode) {
            Array.prototype.forEach.call(
              _dailyAskNode.querySelectorAll('input[data-k],select[data-k],input.da-leap'),
              function (_f) {
                if (_f.tagName === 'SELECT') _f.selectedIndex = 0;
                else if (_f.type !== 'checkbox') _f.value = '';
                else _f.checked = false;
              });
          }
        } catch (eFI) {}
        try { _meFillAll(); } catch (eMF) {}
        try { _renderMeStrip(); } catch (eMS2) {}
        try { renderCheckin(todayIso()); } catch (eRC) {}
        try { if (window.__xmMemRender) window.__xmMemRender(); } catch (eMR) {}
        try { if (window.__rvRenderEntries) window.__rvRenderEntries(); } catch (eRV) {}
        try { _chatChipsPersonalize(); } catch (eCP) {}
        try { _chatContextLineUpdate(); } catch (eCL) {}
        try {
          var _dd = document.getElementById('dailyDetail');
          if (_dd) {
            _dd.hidden = true;
            _dd.innerHTML = '';
            delete _dd.dataset.loaded;
          }
          var _ds = document.getElementById('dailySummary');
          if (_ds) _ds.textContent = '小满正在看今天的盘…';
          loadDaily();
        } catch (eDL) {}
      }
      function _sweepForNewOwner() {
        /* R10：先换世代再清扫——已经在路上的上一任请求回包时
         * 直接被 api() 丢弃，不能复活刚清掉的档案/结果。 */
        _OWNER_EPOCH++;
        /* R3363-P1-7：换号前的本机清扫——把上一任留下的白名单
         * 私密键与视图键全收，再拉回，不碰新凭据/设备戳/owner。 */
        /* R3372-P2-2a：sessionStorage 也进清扫面——hhInvite/shareBy*/
        /* shareBy:* /chatSessionId 等跟「这个人」绑的键此前换主
         * 后残留（wipe 收、这里漏），B 会看到 A 的邀请态与会话锚。 */
        _dataKeys().forEach(function (k) {
          try { localStorage.removeItem(k); } catch (e) {}
        });
        try {
          var _ss = [];
          for (var _si = 0; _si < sessionStorage.length; _si++) {
            var _sk = sessionStorage.key(_si);
            if (_sk && _SDATA_RE.test(_sk)) _ss.push(_sk);
          }
          _ss.forEach(function (k) {
            try { sessionStorage.removeItem(k); } catch (e) {}
          });
        } catch (eSS) {}
        /* R10：histLock 已按 R26 从产品里退役，但它不进云备份白名单；
         * _dataKeys() 漏扫时，老设备上前任 PIN 哈希会跨主残留。 */
        try { localStorage.removeItem('histLock'); } catch (eHL) {}
        _clearAccountKeys();
        _resetPersonalSurface();
      }
      var _nick = document.getElementById('acctNick');
      var _pass = document.getElementById('acctPass');
      var _form = document.getElementById('acctForm');
      var _logged = document.getElementById('acctLogged');
      var _status = document.getElementById('acctStatus');
      var _who = document.getElementById('acctWho');
      var _lastSync = document.getElementById('acctLastSync');
      var _backend = '', _issue = '';
      function _creds() {
        try {
          var cj = JSON.parse(localStorage.getItem(_KEY) || 'null');
          return (cj && cj.n && cj.p) ? cj : null;
        } catch (e) { return null; }
      }
      function _saveCreds(n, p) {
        try {
          localStorage.setItem(_KEY, JSON.stringify({ n: n, p: p }));
        } catch (e) {}
        /* R21（用户直报）：登录闸挂在唯一的凭据写入口上——注册/登录/退出
         * 三条路全都经 _saveCreds，在这里过闸不会漏（实测 __acctCredsChanged
         * 只被跨 tab 的 storage 事件触发，同 tab 注册根本不走它）。 */
        if (typeof _authGate === 'function') _authGate();
      }
      /* R29-b：页面加载即恢复登录态——老包云端里可能留着改名前的
         档案名，进页面就校正，不必等用户再点一次登录。 */
      try {
        var _c0 = _creds();
        if (_c0 && _c0.n) _syncMeName(_c0.n);
      } catch (eSN0) {}
      function _acctRender() {
        /* R22c：性别钮无条件绑——此前只挂在「已登录」分支里，注册时
         * （未登录）点「男生」没有监听器，_acctGender() 恒回 'f'，
         * 男生也被分到女生头像池。 */
        _bindGender();
        var c = _creds();
        if (c) {
          _form.hidden = true;
          _logged.hidden = false;
          _who.textContent = c.n;
          _acctFace();
          setTimeout(_revealIfReady, 400);
          var _ls = '', _lp = '';
          try { _ls = localStorage.getItem(_SYNC_KEY) || ''; } catch (e) {}
          try { _lp = localStorage.getItem(_PULL_KEY) || ''; } catch (e) {}
          /* R77：云端有备份而本机没传过时明说——此前的「没传过」
           * 让人以为云端是空的（用户实测在 Chrome 上看成「没传过」，
           * 其实那份档案是从另一台设备推上去的）。 */
          _lastSync.textContent = _ls
            ? ('上次备份 ' + _ls + (_lp ? ' · 上次恢复 ' + _lp : ''))
            : (_lp ? ('这台设备还没保存过 · 上次恢复 ' + _lp)
                   : (_cloudTs() ? '账号里已有备份 · 这台设备还没保存过'
                                 : '还没有备份'));
        } else {
          _form.hidden = false;
          _logged.hidden = true;
        }
        /* R74：账号状态只说登录态；服务器/云端/本机库是实现细节，
         * 不进默认界面。异常仍由 _issue 原样提示。 */
        _status.textContent = _issue ? _issue : (c ? '已登录' : '未登录');
        /* R20（用户直报）：日卡顶行账号钮跟着登录态刷——已登录显昵称，
         * 退出回「🔐 账号」。 */
        if (typeof _dailyAcctText === 'function') _dailyAcctText();
        if (typeof _authGate === 'function') _authGate();
      }
      window.__acctRender = _acctRender;
      /* R3363-P1-5：B tab 的 storage 事件报「凭据换了昵称」——
       * 免登出切号也要走登出同款的镜像/戳清除，不然新账号看到
       * 旧账号的视图、还把数据推串号。 */
      window.__acctCredsChanged = function (oldRaw) {
        /* R21（用户直报）：凭据一有变动就过登录闸——注册成功/登录成功/
         * 退出登录/跨 tab 换主，四条路全经这里，比在各 handler 里补调用
         * 更不容易漏（实测注册成功后 _acctRender 不走，闸就不收）。 */
        if (typeof _authGate === 'function') _authGate();
        try {
          var _oc = JSON.parse(oldRaw || 'null');
          var _nc = _creds();
          if (_oc && _oc.n && _nc && _nc.n !== _oc.n) {
            /* R3372-P0-2b：多 Tab 换主同口径——只清镜像不够，共享
             * localStorage 里 A 的私密键会混进 B 的自动推；与
             * 单 Tab 换主同款，整份清扫（幂等，与发起 tab 互补）。 */
            _sweepForNewOwner();
          }
        } catch (e) {}
      };
      /* R4947：同步冲突就地给两个可执行出口。旧文案指向已删除的
       * 「从云端拉回」按钮，用户遇到冲突没有任何下一步。 */
      var _conflictAt = '';
      function _conflictShow(at) {
        _conflictAt = at || '';
        var _cf = document.getElementById('acctConflict');
        if (_cf) _cf.hidden = false;
      }
      function _conflictHide() {
        _conflictAt = '';
        var _cf = document.getElementById('acctConflict');
        if (_cf) _cf.hidden = true;
      }
      /* R4947：游客转登录前的本机数据快照。云端导入只写它带来的键，
       * 天然能合进本地独有记录；同名键冲突时由用户明确选谁优先，
       * 不再静默覆盖。 */
      var _GUEST_DATA_RE = /^(me$|me:partner$|hlask$|checkin:|checkinBuff:|mood:|moodlv:|moodjar:|ritual:|journal:|wishbottle$|wishfulfilled$|futureLetters|chatTranscript|chat:topics$|chat:cards$|chat:events$|tr:hist$|tr:collect:|qian:|ansb:|muyu:|manifest:|mochi:|shred:|couple:|dday:|es:)/;
      function _guestDataSnapshot() {
        var out = {};
        try {
          _dataKeys().forEach(function (k) {
            if (!_GUEST_DATA_RE.test(k)) return;
            var v = null;
            try { v = localStorage.getItem(k); } catch (e) {}
            if (v != null && v !== '') out[k] = v;
          });
        } catch (e) {}
        return out;
      }
      function _restoreGuestSnapshot(snap) {
        var keys = Object.keys(snap || {});
        var _tcMoved = false;
        keys.forEach(function (k) {
          /* R120：游客牌册转账号要写到当前 owner；原样恢复
           * tr:collect:_guest 会在登录后静默隐身。 */
          if (k.indexOf('tr:collect:') === 0) {
            try {
              if (_tarotCollectionMergeInto(JSON.parse(snap[k]))) _tcMoved = true;
            } catch (eTCR) {}
            return;
          }
          try { localStorage.setItem(k, snap[k]); } catch (e) {}
        });
        if (_tcMoved) keys.push(_tarotCollectionKey());
        try { _refreshImportedViews(keys); } catch (eR) {}
      }
      var _syncBusy = false, _pullBusy = false;
      /* R77：opt.reportFail——自动/后台推失败仍要说一句。注册首推
       * 走的是静默 keepalive（showOk=false），推失败时用户屏幕上
       * 什么都没有，转头就忘——账号卡显示「没传过」，换设备登录
       * 才发现云端是空的（用户实测踩过）。手动点、登录补推这些
       * 有人等着的路径照旧由 showOk 说话。 */
      async function _push(showOk, keepAlive, opt) {
        opt = opt || {};
        var _sayFail = function (m) {
          /* R77：推失败就留 pending——开页补推一条全量，不让云端
           * 停在旧包（此前只有「包太大」才留痕，网络失败的推
           * 静默蒸发，用户以为同步好了）。 */
          try { localStorage.setItem(_PEND_KEY, '1'); } catch (eP) {}
          if (showOk || opt.reportFail) showToast(m, 'warn');
        };
        var c = _creds();
        if (!c) return;
        /* R3363-P2-11：拉回在途时 push 会和导入交错产出撕裂
         * bundle（LS 段与服务端段取自不同时刻）——等拉回落地。 */
        if (_pullBusy) {
          var _wP = Date.now();
          while (_pullBusy && Date.now() - _wP < 15000) {
            await new Promise(function (r) { setTimeout(r, 200); });
          }
          if (_pullBusy) return;
        }
        /* R3362（冒烟实锤）：手动点「立刻同步」撞上自动推在途——
         * 旧版静默 return，用户点了没反应。手动点等在途落完再推。 */
        if (_syncBusy) {
          if (!showOk) return;
          var _w0 = Date.now();
          while (_syncBusy && Date.now() - _w0 < 15000) {
            await new Promise(function (r) { setTimeout(r, 200); });
          }
          if (_syncBusy) {
            showToast('正在保存到账号，稍等一下再点', 'warn');
            return;
          }
        }
        _syncBusy = true;
        try {
          var bundle = await _buildBackupBundle();
          delete bundle._noLedger;
          /* R3362（R3359 审-P2）：payload 服务端帽 1.2MB——台账/线程
           * 养肥后超限恒 422，自动推静默失败用户以为在同步。超限先
           * 裁尾部台账与线程，保住偏好与近期记录。 */
          /* R3363-P1-8：备份包带设备戳——拉回时发现「这包不是我
           * 这台最近传的」能点出多设备在同时写。 */
          bundle.dev = _devId();
          bundle.ver2 = 1;
          var _pl = JSON.stringify(bundle);
          /* R3363-P1-3：keepalive 体上限 64KiB——养肥的备份必
           * 超限，hide 保命推静默 TypeError。 */
          /* R3372-P0-1：缩水包绝不上云——此前超限只推偏好段，
           * 服务端无条件覆盖会把云端全量降成 ~370B 空壳，台账
           * /收藏/线程静默蒸发。超限就放弃本次推（数据在本机
           * 完好），置 pending 由开页/下次前台推补回全量。 */
          if (keepAlive && _pl.length > 60000) {
            try { localStorage.setItem(_PEND_KEY, '1'); } catch (e) {}
            return;
          }
          var _trimmed = false;
          /* R3514（探针 413 实测）：旧阈值只卡字符 1.1M——
           * CJK 三字节下 1.1M 字符 ≈ 3.3MB 超 body 1.5MB 帽，
           * 恒被 413 拒。双边界：payload 字段帽 1.2M 字符留头
           * → 1.15M；body 帽 1.5MB 减信封开销 → 1.4MB 字节。 */
          var _bkBytes = function () {
            try { return new Blob([_pl]).size; }
            catch (eBB) { return _pl.length * 3; }
          };
          while (_pl.length > 1150000 || _bkBytes() > 1400000) {
            var _cut = false;
            if (Array.isArray(bundle.records) && bundle.records.length) {
              bundle.records.pop(); _cut = true;
            }
            if (Array.isArray(bundle.threads) && bundle.threads.length) {
              bundle.threads.pop(); _cut = true;
            }
            if (!_cut && bundle.browser) {
              /* R3457-P1（探针实测 413）：records/threads 裁光仍
               * 超限——重量在 browser 段大键（paipan_mirror 明细
               * ~50KB/条、聊天稿）。逐轮裁最重的键：mirror 先
               * 剥 details 旧明细（壳留下），其余大键整条丢
               * （本机完好，云只带近期——与裁台账同口径）。
               * R3462s-2：字段名修正——键表挂在 bundle.browser
               * （不是 .local），上版落空直接 break 仍有 413。 */
              var _bigK = '', _bigN = 0;
              for (var _lk in bundle.browser) {
                var _lv = bundle.browser[_lk];
                if (typeof _lv === 'string' && _lv.length > _bigN) {
                  _bigN = _lv.length; _bigK = _lk;
                }
              }
              if (_bigK) {
                if (_bigK.indexOf('paipan_mirror_v1') === 0) {
                  try {
                    var _mrm = JSON.parse(bundle.browser[_bigK]);
                    var _dk = _mrm && _mrm.details &&
                      Object.keys(_mrm.details);
                    if (_dk && _dk.length) {
                      delete _mrm.details[_dk[0]];
                      bundle.browser[_bigK] = JSON.stringify(_mrm);
                    } else {
                      delete bundle.browser[_bigK];
                    }
                  } catch (eMr) { delete bundle.browser[_bigK]; }
                } else {
                  delete bundle.browser[_bigK];
                }
                _cut = true;
              }
            }
            if (!_cut) break;
            _trimmed = true;
            _pl = JSON.stringify(bundle);
          }
          /* R3362（R3359 审-P0）：必须走 postJSON——裸 api() POST 不
           * 带 Content-Type，浏览器发 text/plain 恒 422。 */
          /* R3372-P2-1：带上本机记的云端戳——另一台设备先推过
           * 服务端拒写回 conflict，不再静默 LWW 互踩。 */
          var _cts = null;
          try { _cts = localStorage.getItem(_CLOUDTS_KEY) || null; }
          catch (eC) {}
          var r = await postJSON('/api/account/backup/push', {
            nickname: c.n, passcode: c.p, payload: _pl,
            base_updated_at: _cts },
            { silent: !showOk, keepalive: !!keepAlive });
          if (r && r.ok && _trimmed && showOk) {
            showToast('内容有点多，这次先存了近期部分', 'warn');
          }
          if (r && r.ok) {
            _conflictHide();
            try {
              localStorage.setItem(_SYNC_KEY,
                new Date().toLocaleString('sv').slice(0, 16));
              if (r.updated_at) {
                localStorage.setItem(_CLOUDTS_KEY, r.updated_at);
              }
              if (_pl.length <= 60000 || !keepAlive) {
                localStorage.removeItem(_PEND_KEY);
              }
            } catch (e) {}
            _acctRender();
            if (showOk) {
              showToast('备份好啦', 'info');
            }
          } else if (r && r.conflict) {
            /* R3372-P2-1：并发冲突——提示先拉回。
             * R3421-P0-1（审）：冲突时不能把云端 updated_at 记进
             * 本机基线——记了下一次推校验必过，双设备 visibilitychange
             * 自动推会永久静默互踩（A 冲突→记 B 戳→A 再推盖掉 B）。
             * 基线只在 push 成功或 pull 落地后前移。
             * R4947：出口画在账号卡内，不再指向不存在的旧按钮。 */
            _conflictShow(r.updated_at || '');
            showToast('另一台设备也改了手账——到「我的 · 账号」选保留哪份',
              'warn');
          } else {
            _sayFail((r && r.msg) || '没保存到账号，过会儿再试');
          }
        } catch (e) {
          _sayFail('没保存到账号：' + _humanizeErr(e.message || e));
        } finally { _syncBusy = false; }
      }
      window.__acctPush = _push;
      var _pullArm = false, _pullArmT = null;
      /* R77（用户实测双设备不同步）：编辑即推——此前改完档案只靠
       * 「切走标签页才推」，移动端关页/杀进程那一下 keepalive 也
       * 未必活下来，云端就停在旧档。_meSave 末尾挂这个钩子，2.5s
       * 防抖合掉连续写（打卡/心情/档案连改只推一份）。
       * 拉回在途不推——否则刚拉下来的包又被原样推回去，白涨一次
       * 云端 updated_at，别的设备跟着做一次无用的自动拉回。 */
      var _dirtyT = null;
      function _acctDirtyPush() {
        if (_pullBusy || !_creds()) return;
        if (_dirtyT) clearTimeout(_dirtyT);
        _dirtyT = setTimeout(function () {
          _dirtyT = null;
          _push(false, false);
        }, 2500);
      }
      window.__acctDirtyPush = _acctDirtyPush;
      /* R77：开页/回前台探一次云端版本。联网调研结论：多设备同步
       * 的行业口径是「前台即同步」——已登录的设备不能只在登录那一刻
       * 问云端，否则另一台改了档案，这台刷新多少次都看不见（用户
       * 实测：Chrome 注册、DuckDuckGo 改生日，Chrome 反复刷新不更新）。
       * 轻量 meta 只比 updated_at（UTC ISO 串，字典序=时间序），
       * 严格新于本机基线才拉整包；云端更旧只对齐基线不动本机数据。 */
      var _META_TTL_MS = 45000, _metaLastAt = 0, _autoPulling = false;
      function _cloudTs() {
        try { return localStorage.getItem(_CLOUDTS_KEY) || ''; }
        catch (e) { return ''; }
      }
      async function _autoSyncCheck(why) {
        var c = _creds();
        if (!c) return;
        /* R4947：冲突待用户裁决期间，自动拉回不得抢先把本机盖掉。 */
        if (_conflictAt) return;
        if (_syncBusy || _pullBusy || _autoPulling) return;
        var _t = Date.now();
        if (_t - _metaLastAt < _META_TTL_MS) return;
        _metaLastAt = _t;
        var _base = _cloudTs();
        var r = null;
        try {
          r = await postJSON('/api/account/backup/meta',
            { nickname: c.n, passcode: c.p }, { silent: true });
        } catch (eM) { return; }
        if (!r || !r.ok || !r.updated_at) return;
        if (r.updated_at === _base) return;
        if (r.updated_at < _base) {
          /* 云端比本机已知的旧（刚在别处推过/刚拉过）——只把基线
           * 对齐，不拿旧包盖本机。 */
          try { localStorage.setItem(_CLOUDTS_KEY, r.updated_at); }
          catch (eB) {}
          return;
        }
        _autoPulling = true;
        try { await _pull({ quiet: true, why: why }); }
        finally { _autoPulling = false; }
      }
      window.__acctAutoSync = _autoSyncCheck;
      async function _pull(opt) {
        opt = opt || {};
        var c = _creds();
        if (!c) return;
        /* R3363-P2-11：零在途锁时双点=双份导入（双倍请求+双 toast）；
         * 与 push 互不感知还会产出撕裂 bundle。 */
        if (_pullBusy) {
          showToast('正在恢复，稍等下', 'warn');
          return;
        }
        /* R3421-P2-5（审）：pull 撞上在途 push 会把云端旧版再写
         * 一遍——与 push 侧双向等待同口径，等在途推落完再拉。 */
        if (_syncBusy) {
          var _wS = Date.now();
          while (_syncBusy && Date.now() - _wS < 15000) {
            await new Promise(function (r) { setTimeout(r, 200); });
          }
          if (_syncBusy) {
            showToast('正在保存到账号，保存完再恢复', 'warn');
            return;
          }
        }
        _pullBusy = true;
        /* R3363-P1-2：拉回发起时给白名单键拍快照——在途窗口里
         * 本机被改的键（刚写的心情/刚打的卡）不该被云端旧值盖掉，
         * 落地时 diff 保住本机新值并点名。 */
        var _snap = {};
        _dataKeys().forEach(function (k) {
          try { _snap[k] = localStorage.getItem(k); } catch (e) {}
        });
        /* R3421-P1-2：wipe 世代戳随快照一起留——落地比对用。 */
        var _we = window.__wipeEpoch || 0;
        try {
          var r = await postJSON('/api/account/backup/pull', {
            nickname: c.n, passcode: c.p }, { silent: true });
          if (r && r.ok && r.payload) {
            try {
              var _b0 = JSON.parse(r.payload);
              var _ex = Date.parse((_b0 && _b0.exported_at) || '');
              var _ls0 = Date.parse(
                (localStorage.getItem(_SYNC_KEY) || '')
                .replace(' ', 'T'));
              /* R3363-P2-9：原生 confirm 换两段式按钮（全站口径）——
               * 云端比本机上次同步旧 60s+，再点一次才拉回。 */
              /* R77：quiet=自动拉回。「云端比本机旧」那条二次确认闸
               * 只给手动拉——人点了就得防它盖掉较新的本机数据；自动拉
               * 只在云端严格新于本机已知基线时触发，语义上已经保证不会
               * 拿旧包盖新数据，再过一次闸只会让它永远拉不回来。 */
              if (_ex && _ls0 && _ex < _ls0 - 60000 && !_pullArm &&
                  !opt.quiet && !opt.force) {
                _pullArm = true;
                if (_pullArmT) clearTimeout(_pullArmT);
                _pullArmT = setTimeout(function () {
                  _pullArm = false;
                }, 8000);
                showToast('账号里这份手账较旧，会盖掉这台设备上较新的' +
                          '内容——8 秒内再点一次确认',
                          'warn');
                return;
              }
              _pullArm = false;
              /* R3363-P1-8：包上设备戳与本机不同且比上次上传
               * 新——另一台设备刚写过，点一句不拦路。 */
              if (_b0 && _b0.dev && _b0.dev !== _devId() &&
                  _ex && _ls0 && _ex > _ls0 + 60000 && !opt.quiet) {
                showToast('另一台设备最近也保存过——已恢复最新这份',
                          'info');
              }
              /* R3363-P2-14：旧版页面打的包没有 ver2——新功能的
               * 键可能没带，明说不静默。 */
              if (_b0 && !_b0.ver2 && !opt.quiet) {
                showToast('这份备份是旧版本存的，新内容可能' +
                          '没带齐', 'warn');
              }
            } catch (eCmp) {}
            /* R3421-P1-2：拉回在途窗口里用户点了「忘掉我的
             * 数据」——世代戳变了整包不落盘（否则清掉的键立刻
             * 复活，wipe 形同虚设）。 */
            if ((window.__wipeEpoch || 0) !== _we) {
              showToast('你刚清掉手账，这次不会恢复', 'warn');
              return;
            }
            await _importBackupText(r.payload,
              { changed: _snap });
            /* R29-a：拉回会把云端那份 me 原样写回本机——云端里的
               档案名若是改名之前打的包，旧名字就跟着复活（用户直报
               「没有改那个小霖和小静」的根因：TA 点的是「从云端拉回」，
               而 _syncMeName 原先只挂在登录/注册上）。账号昵称是登录
               身份，拉回后以它为准再盖一次。 */
            try { _syncMeName(c.n); } catch (eSNP) {}
            try {
              localStorage.setItem(_PULL_KEY,
                new Date().toLocaleString('sv').slice(0, 16));
              /* R3372-P2-1：拉回后记云端戳——下次 push 以这份为
               * 基线，刚拉过的版本再推回不会误报冲突。 */
              if (r.updated_at) {
                localStorage.setItem(_CLOUDTS_KEY, r.updated_at);
              }
            } catch (e) {}
            /* R4945：不再整页 reload。_importBackupText 已按导入键
             * 就地刷新主题/档案/打卡/心情/当前仪式视图；移动端被外部
             * 事件打断是常态，后台同步不该把用户正在读的页面刷掉。 */
            if (opt.quiet) {
              /* R77：自动拉回也说一句——不挡页面，只交代状态。 */
              showToast('另一台设备刚更新了档案——已恢复最新这份', 'info');
            }
            _conflictHide();
            return true;
          } else {
            if (!opt.quiet) {
              showToast((r && r.msg) || '账号里还没有备份', 'warn');
            }
          }
        } catch (e) {
          if (!opt.quiet) {
            showToast('暂时恢复不了：' + _humanizeErr(e.message || e), 'error');
          }
        } finally { _pullBusy = false; }
      }
      /* R20（用户直报）：生辰一并读走——注册要，登录也读（老账号云端
       * 没档时按填的补）。校验只做「注册必须填全」：年月日为数字且在
       * 合法区间；时辰选填但填了就得是 0–23。更硬的边界（未来年、农历
       * 换算失败、时辰归一）全部交给 _meSaveFromBirth/_meSave，不重复造。 */
      /* R22（用户要「男生头像/女生头像，女生多一点，随机分一张」）：
       * 注册时按性别从池里随机取一张存进 me.av——me$ 在 _DATA_RE 备份
       * 白名单里，换设备登录原样带回，不用用户选。 */
      var _AVATAR_POOL = {
        f: ['avatar-f1.jpg', 'avatar-f2.jpg', 'avatar-f3.jpg',
            'avatar-f4.jpg', 'avatar-f5.jpg', 'avatar-f6.jpg'],
        m: ['avatar-m1.jpg', 'avatar-m2.jpg', 'avatar-m3.jpg']
      };
      function _pickAvatar(g) {
        var _c = _genderCode(g);
        var _p = _c === 'm' ? _AVATAR_POOL.m
          : (_c === 'f' ? _AVATAR_POOL.f
            : _AVATAR_POOL.f.concat(_AVATAR_POOL.m));
        return _p[Math.floor(Math.random() * _p.length)];
      }
      /* R25（用户直报「首页用户名旁边没有头像」）：me.av 会缺——老账号
       * 注册时还没有这功能、云端拉回缺字段、或用户手清过。缺了就按
       * 「昵称+性别」确定性兜底一张：同一个人永远同一张，不会每次刷新
       * 换脸；也别让头像位空着假装有头像。 */
      /* R75d（用户实测「新注册了一个账号，头像还是之前那个号的，
       * 没有及时更新过来」）：这里原本还有一层 _avatarOf 委托，紧接着
       * window.__avatarOf = _avatarOf；而 _avatarOf 内部调的
       * __avatarOf() 解析到的正是刚挂上去的全局属性——就是它自己。
       * 无限递归被 try/catch 吞掉，最后永远 return 池里第一张 =
       * avatar-f1.jpg。于是全站共用同一张默认脸，me.av 写了也显示不
       * 出来（用户以为「还是上一个号的头像」，其实是所有人的默认脸）。
       * 删掉这层有害委托：真实现早就由 _dailyAcctText 旁边那份
       * window.__avatarOf = __avatarOf 挂全局了，一份就够，不维护
       * 第二套算法。 */
      function _acctGender() {
        var _on = document.querySelector('.acct-gender-btn.is-on');
        return _genderCode(_on && _on.getAttribute('data-g'));
      }
      /* R22：性别软分段钮（幂等） */
      function _bindGender() {
        var _btns = document.querySelectorAll('.acct-gender-btn');
        for (var i = 0; i < _btns.length; i++) {
          if (_btns[i].dataset.gbound) continue;
          _btns[i].dataset.gbound = '1';
          _btns[i].addEventListener('click', function () {
            var _all = document.querySelectorAll('.acct-gender-btn');
            for (var j = 0; j < _all.length; j++) {
              _all[j].classList.remove('is-on');
              _all[j].setAttribute('aria-pressed', 'false');
            }
            this.classList.add('is-on');
            this.setAttribute('aria-pressed', 'true');
          });
        }
      }
      /* R22：账号头像行——me.av 有就显示，随备份走 */
      function _acctFace() {
        var _who = document.getElementById('acctWho');
        if (!_who) return;
        var _row = document.getElementById('acctWhoRow');
        if (!_row) {
          _row = document.createElement('div');
          _row.id = 'acctWhoRow'; _row.className = 'acct-who-row';
          var _im = document.createElement('img');
          _im.id = 'acctFace'; _im.className = 'acct-face';
          _im.alt = ''; _im.hidden = true;
          _row.appendChild(_im);
          if (!_who.parentNode) return;
          _who.parentNode.insertBefore(_row, _who);
          _row.appendChild(_who);
        }
        var _im = document.getElementById('acctFace');
        /* R25：老账号没有 me.av 也要有脸——走全局唯一那份确定性兜底。
         * R75d：原来调的是本 IIFE 的 _avatarOf，那层有害委托已删（自指
         * 递归把所有人锁成 avatar-f1），改调 window.__avatarOf。 */
        var _av = '';
        try { _av = window.__avatarOf(); } catch (eA5) {}
        if (!_im) return;
        if (_av) { _im.src = '/static/avatars/' + _av; _im.hidden = false; }
        else { _im.hidden = true; }
      }
      /* R22b：档案齐了就拆封面——注册/登录/刷新都经 _acctRender，
       * 但封面 click 由日卡 IIFE 绑，_init 时可能还没绑上，故延迟一拍。 */
      function _revealIfReady() {
        try {
          var _m = _meGet('me');
          if (!(_m && _m.y && _m.m && _m.d)) return;
          var _c = document.getElementById('dailyCover');
          if (_c && !_c.classList.contains('open')) _c.click();
        } catch (eRr) {}
      }
      function _readFields() {
        var n = (_nick.value || '').trim();
        var p = (_pass.value || '').trim();
        if (!n) { showToast('先给自己起个名', 'warn'); return null; }
        if (p.length < 6) {
          showToast('口令码至少 6 位', 'warn');
          return null;
        }
        var _b = {};
        [['y', 'acctY'], ['m', 'acctM'], ['d', 'acctD'], ['h', 'acctH']]
          .forEach(function (pair) {
            var elx = document.getElementById(pair[1]);
            var v = elx ? String(elx.value || '').trim() : '';
            _b[pair[0]] = v === '' ? null : v;
          });
        return { n: n, p: p, b: _b, g: _acctGender() };
      }
      /* 返回 null 表示放行（登录态下生辰可空）；否则返回提示语。 */
      function _birthErr(b) {
        if (!b) return null;
        var _y = +b.y, _m = +b.m, _d = +b.d;
        if (b.y == null || b.m == null || b.d == null) {
          return '生辰填上年月日，礼物会照着这个包；填错也能改';
        }
        if (!(+b.y >= 1900 && +b.y <= 2100)) return '年份看着不太对哦';
        if (!(_m >= 1 && _m <= 12)) return '月份得在 1 到 12 之间';
        if (!(_d >= 1 && _d <= 31)) return '日子得在 1 到 31 之间';
        if (b.h != null && !(+b.h >= 0 && +b.h <= 23)) {
          return '时辰填 0 到 23；不知道可以留空';
        }
        return null;
      }
      /* 落档并刷新日卡——await 后再 _push，首份云备份才带得上生日。 */
      async function _saveBirthThen(okMsg) {
        var f = _readFields();
        if (!f) return false;
        var _noBirth = f.b && f.b.y == null && f.b.m == null &&
          f.b.d == null && f.b.h == null;
        if (!_noBirth) {
          var _err = _birthErr(f.b);
          if (_err) { showToast(_err, 'warn'); return false; }
        }
        var _gcF = _genderCn(f.g);
        if (_noBirth) {
          /* R22：没填生辰也要分头像；R11 起性别未知只分中性随机头像，
           * 不把未知性别写成女。 */
          var _recA = { av: _pickAvatar(f.g) };
          if (_gcF) _recA.g = _gcF;
          try { _meSave('me', _recA); }
          catch (eA0) {}
          showToast(okMsg, 'info'); return true;
        }
        if (!_gcF) {
          showToast('性别会影响排盘，点一下女生或男生再注册', 'warn');
          return false;
        }
        try {
          await _meSaveFromBirth('me', {
            y: +f.b.y, m: +f.b.m, d: +f.b.d,
            h: f.b.h == null ? null : +f.b.h, n: f.n,
            g: _gcF, av: _pickAvatar(f.g) });
        } catch (eB) {
          showToast('生辰没存上，这次先给你今日通用的礼物', 'warn');
        }
        showToast(okMsg, 'info');
        return true;
      }
      /* R28-b：登录/注册分模式。_acctMode 'login' | 'reg'。 */
      var _acctMode = 'login';
      /* R126：游客已经在本机填过小档案时，注册表单不该让人重抄一遍。
       * 只补空字段/未选性别；用户已经亲手改过的输入不被覆盖。 */
      function _prefillRegFromMe() {
        try {
          var _pm = _meGet('me');
          if (!_pm) return;
          var _nickEl = document.getElementById('acctNick');
          if (_nickEl && !_nickEl.value && _pm.n) _nickEl.value = String(_pm.n);
          [['y', 'acctY'], ['m', 'acctM'], ['d', 'acctD'], ['h', 'acctH']]
            .forEach(function (pair) {
              var _pe = document.getElementById(pair[1]);
              if (_pe && !_pe.value && _pm[pair[0]] != null && _pm[pair[0]] !== '') {
                _pe.value = String(_pm[pair[0]]);
              }
            });
          var _pg = _genderCode(_pm.g);
          if (_pg && !document.querySelector('.acct-gender-btn.is-on')) {
            var _pb = document.querySelector('.acct-gender-btn[data-g="' + _pg + '"]');
            if (_pb) {
              document.querySelectorAll('.acct-gender-btn').forEach(function (x) {
                x.classList.remove('is-on');
                x.setAttribute('aria-pressed', 'false');
              });
              _pb.classList.add('is-on');
              _pb.setAttribute('aria-pressed', 'true');
            }
          }
        } catch (ePR126) {}
      }
      function _acctSetMode(m) {
        _acctMode = m;
        if (m === 'reg') _prefillRegFromMe();
        var _L = document.getElementById('acctTabLogin');
        var _R = document.getElementById('acctTabReg');
        var _B = document.getElementById('acctBirthBox');
        var _G = document.getElementById('acctGenderBox');
        var _GO = document.getElementById('acctGo');
        var _T = document.getElementById('acctTip');
        if (_L) { _L.classList.toggle('is-on', m === 'login'); _L.setAttribute('aria-selected', m === 'login' ? 'true' : 'false'); }
        if (_R) { _R.classList.toggle('is-on', m === 'reg'); _R.setAttribute('aria-selected', m === 'reg' ? 'true' : 'false'); }
        if (_B) _B.hidden = (m !== 'reg');
        if (_G) _G.hidden = (m !== 'reg');
        if (_GO) _GO.textContent = (m === 'reg' ? '注册' : '登录');
        if (_T) _T.textContent = '口令码至少 6 位，记牢它。';
        try { localStorage.setItem('xm_acct_mode', m); } catch (eM) {}
      }
      try {
        var _m0 = localStorage.getItem('xm_acct_mode');
        if (_m0 === 'reg' || _m0 === 'login') _acctSetMode(_m0);
      } catch (eM0) {}
      var _tL = document.getElementById('acctTabLogin');
      var _tR = document.getElementById('acctTabReg');
      if (_tL) _tL.addEventListener('click', function () { _acctSetMode('login'); });
      if (_tR) _tR.addEventListener('click', function () { _acctSetMode('reg'); });
      var _go = document.getElementById('acctGo');
      if (_go) _go.addEventListener('click', function () {
        var _b = document.getElementById(_acctMode === 'reg' ? 'acctRegister' : 'acctLogin');
        if (_b) _b.click();
      });
      /* R28-b：账号昵称是登录身份，作为唯一真源；档案名 me.n 跟随它。
       * 用户直报「排盘历史是小静，个人账号是小霖（我以小静身份注册登录，
       * 但是我后面又改了名字，可能没有一起同步）」——两个名字各存一份、
       * 谁也不通知谁，就是这个困惑的根。 */
      function _syncMeName(nick) {
        try {
          var _m = _meGet('me') || {};
          if (nick && _m.n !== nick) _meSave('me', { n: nick });
        } catch (eSN) {}
      }
      window.__syncMeName = _syncMeName;
      document.getElementById('acctRegister')
        .addEventListener('click', async function () {
          var f = _readFields();
          if (!f) return;
          /* R11：填了生辰就必须显式选性别；否则宁可先不建档，也不把
           * 未知性别按女生写进档案。 */
          var _hasBirth = !!(f.b && (f.b.y != null || f.b.m != null ||
            f.b.d != null || f.b.h != null));
          if (_hasBirth && !_genderCn(f.g)) {
            showToast('性别会影响排盘，点一下女生或男生再注册', 'warn');
            return;
          }
          try {
            var r = await postJSON('/api/account/register', {
              nickname: f.n, passcode: f.p }, { silent: true });
            if (r && r.ok) {
              /* R3363-P1-7b：注册同样要查前任——共用设备上上一任
               * 没登出，新号注册首推会把 TA 的私密键一起送进
               * 新账号的云备份，先清扫再推。 */
              var _prevReg = '';
              try { _prevReg = localStorage.getItem(_OWNER_KEY) || ''; } catch (e) {}
              if (_prevReg && _prevReg !== f.n) {
                _sweepForNewOwner();
                showToast('这台设备上留着「' + _prevReg +
                  '」的手账，已经清掉了', 'info');
              }
              _saveCreds(f.n, f.p);
              try { localStorage.setItem(_OWNER_KEY, f.n); } catch (e) {}
              /* R3372-低-5：localStorage 硬禁（极端隐私模式）时凭据
               * 落不了盘——注册在服务端建成了但登录态留不住，明说
               * 不然刷新就变陌生人用户还以为是 bug。 */
              if (!_creds()) {
                showToast('这个浏览器存不了登录状态（可能是严格的隐私模式）' +
                          '——刷新后要重新登录', 'warn');
              }
              _acctRender();
              /* R20（用户直报）：生辰在注册时落档——必须在首推之前，
               * 云备份才带得上生日（_DATA_RE 含 me$）；换设备登录拉回
               * 即完整档案，_tryReveal 见 me 有 y/m/d 直接拆礼物，不必
               * 再回首页填那张年月日表单。生辰填不全只提示，不阻断注册
               * 与首推（账号已建成，生日随时能从「你的小档案 · 改」补）。 */
              await _saveBirthThen('注册好啦，正在给你保存第一份档案');
              /* R22b：头像必须单独合并写补一笔——_meSaveFromBirth 的 rec
               * 只挑 h/g/lunar/n/y/m/d，av 会被它整丢掉；这里补上，
               * 首份云备份才带得了头像。 */
              try {
                var _gcReg = _genderCn(_acctGender());
                var _recReg = { av: _pickAvatar(_acctGender()) };
                if (_gcReg) _recReg.g = _gcReg;
                _meSave('me', _recReg);
              } catch (eAvR) {}
              /* R75d（用户实测「新注册了一个账号，头像还是之前那个号的，
                 没有及时更新过来」）：头像在 _meSave 里才落地，而
                 _acctRender()/右上角那张脸在这之前就已经画完——共用设备
                 上（上一任没登出）那张脸停在旧档头像，刷新才变。补一次
                 重渲：右上角头像 + 档案行都按新档刷新。 */
              try { _dailyAcctText(); } catch (eAF1) {}
              try { _renderMeStrip(); } catch (eRS1) {}
              /* R3363-P1-4：注册首推用 keepalive——注册即关页时
               * 普通 fetch 会被掐，首份备份静默丢（此时包小，不
               * 会撞 64KiB 上限）。
               * R77：首推失败要留痕——reportFail 让「注册好了但云
               * 端没收到」这句话真的能出现在屏幕上，不再静默；pending
               * 标记照旧由超限/失败路径留下，开页补推。 */
              _push(false, true, { reportFail: true });
            } else {
              showToast((r && r.msg) || '没注册上，过会儿再试', 'warn');
            }
          } catch (e) {
            showToast('没注册上：' + _humanizeErr(e.message || e), 'error');
          }
        });
      document.getElementById('acctLogin')
        .addEventListener('click', async function () {
          var f = _readFields();
          if (!f) return;
          try {
            var r = await postJSON('/api/account/login', {
              nickname: f.n, passcode: f.p }, { silent: true });
            if (r && r.ok) {
              /* R3363-P1-7：登 A 号再登 B 号——本机残留的 A 私密
               * 键（心情/日记/聊天）会先清扫再拉回，不然下回自动推
               * 把 A 的东西打进 B 的云备份。 */
              var _prevOwner = '';
              try {
                _prevOwner = localStorage.getItem(_OWNER_KEY) || '';
              } catch (e0) {}
              var _guestSnap = (!_prevOwner) ? _guestDataSnapshot() : {};
              var _hasGuestData = Object.keys(_guestSnap).length > 0;
              if (_prevOwner && _prevOwner !== f.n) {
                _sweepForNewOwner();
                showToast('这台设备上还有上一个账号的手账，' +
                          '已经清掉了', 'info');
              }
              _saveCreds(f.n, f.p);
              try { localStorage.setItem(_OWNER_KEY, f.n); } catch (e) {}
              /* R3372-低-5：localStorage 硬禁时登录态留不住，明说。 */
              if (!_creds()) {
                showToast('这个浏览器存不了登录状态（可能是严格的隐私模式）' +
                          '——刷新后要重新登录', 'warn');
              }
              _acctRender();
              /* 登录即拉回——这是换设备的主场景。R4947：游客先在
               * 本机攒过数据时，不再让云端静默盖掉；先让用户选
               * 「本机优先合并」还是「以云端为准」。 */
              var _mergeLocal = false;
              if (_hasGuestData) {
                var _metaL = null;
                try {
                  _metaL = await postJSON('/api/account/backup/meta', {
                    nickname: f.n, passcode: f.p }, { silent: true });
                } catch (eMetaL) {}
                if (_metaL && _metaL.ok && _metaL.updated_at) {
                  _mergeLocal = (await _acctChoice(
                    '这台设备上已经有一份手账',
                    '账号里也有一份档案。选「合并」会保留这台设备上的打卡、心情和还没保存到账号的内容；选「账号里这份」则以账号里的档案为准。',
                    [{ label: '合并，保留这台设备这份', value: 'local' },
                     { label: '用账号里这份', value: 'cloud' }]
                  )) === 'local';
                }
              }
              var _pulled = await _pull({ force: true });
              if (_mergeLocal && _pulled) {
                _restoreGuestSnapshot(_guestSnap);
                _push(false, false);
                showToast('这台设备上的手账已合并，正在保存到账号', 'info');
              }
              _syncMeName(f.n);
              /* R75d：登录拉回的云端档里可能带着另一个头像（换设备主
                 场景）——拉完就重渲，别让右上角那张脸停在本地旧档上。 */
              try { _dailyAcctText(); } catch (eAF2) {}
              try { _renderMeStrip(); } catch (eRS2) {}
              /* R20（用户直报）：老账号（本功能上线前注册）云端备份里
               * 没有 me 生辰档——登录时按表单填的补一份并推回云端，
               * 下次换设备登录就是完整档案、礼物直接拆。云端已有档的
               * 不动（以云端为准，本地表单填什么都不覆盖）。 */
              var _meL = null;
              try { _meL = _meGet('me'); } catch (eML) {}
              if (!(_meL && _meL.y && _meL.m && _meL.d) && f.b && f.b.y) {
                var _errL = _birthErr(f.b);
                if (!_errL) {
                  try {
                    await _meSaveFromBirth('me', {
                      y: +f.b.y, m: +f.b.m, d: +f.b.d,
                      h: f.b.h == null ? null : +f.b.h, n: f.n,
                      g: _genderCn(f.g), av: _pickAvatar(f.g) });
                    _push(false, true);
                    showToast('生辰补上啦，已备份好', 'info');
                  } catch (eBL) {}
                }
              }
            } else {
              showToast((r && r.msg) || '名字或口令码不对', 'warn');
            }
            /* R22（用户直报「登录进去礼物没有自动打开，还要我点」）：
             * 生辰拉齐了就把封套拆掉——此前只有点封面才走 _tryReveal，
             * 登录后档案虽已就位，封面仍盖着。 */
            _revealIfReady();
          } catch (e) {
            showToast('登不上：' + _humanizeErr(e.message || e), 'error');
          }
        });
      /* R32：按钮已从 DOM 撤掉，补空值保护——不然这里直接抛错，
         把后面 acctPull/acctLogout 的绑定一起带走。 */
      var _sn = document.getElementById('acctSyncNow');
      if (_sn) _sn.addEventListener('click', function () { _push(true); });
      var _pl = document.getElementById('acctPull');
      if (_pl) _pl.addEventListener('click', function () { _pull(); });
      var _uc = document.getElementById('acctUseCloud');
      if (_uc) _uc.addEventListener('click', async function () {
        if (_uc.dataset.busy === '1') return;
        _uc.dataset.busy = '1';
        try {
          var _okp = await _pull({ force: true });
          if (_okp) {
            _conflictHide();
            showToast('已改用账号里这份；这台设备上还没保存到账号的改动不会保留', 'info');
          }
        } finally { _uc.dataset.busy = ''; }
      });
      var _ul = document.getElementById('acctUseLocal');
      if (_ul) _ul.addEventListener('click', async function () {
        if (_ul.dataset.busy === '1') return;
        _ul.dataset.busy = '1';
        try {
          /* 用户明确选本机后，把基线前移到冲突时看到的云端版本，
           * 下一次 push 才能合法覆盖；若云端又更新，会再次冲突。 */
          if (_conflictAt) {
            try { localStorage.setItem(_CLOUDTS_KEY, _conflictAt); }
            catch (eC) {}
          }
          await _push(true, false);
        } finally { _ul.dataset.busy = ''; }
      });
      document.getElementById('acctLogout')
        .addEventListener('click', function () {
          try {
            localStorage.removeItem(_KEY);
            /* R3362（R3359/60 审-P2/P1）：lastsync 与四组镜像键是
             * 跟「这个账号」绑的视图——登出不收，下个账号先看到别人
             * 的同步时间与旧镜像行（跨账号串味）。 */
            /* R3372-P0-2：owner 要留到下一任落地——登出删它会让
             * 换主清扫永不可达（登录侧 _prevOwner 恒空），A 的私密
             * 键原样混进 B 的云备份。同号再登不触发清扫，数据留住。 */
            _clearAccountKeys();
          } catch (e) {}
          /* R4947：退出只是把账号牌摘下来，不该把全屏登录墙砸回来。
           * 保持游客可读态；本机数据不动，账号云备份也还在。 */
          try { localStorage.setItem('xmguest', '1'); } catch (eG2) {}
          _acctRender();
          showToast('已退出，还能先逛着', 'info');
        });
      /* 后台/关页时自动推一份——visibilitychange 比 beforeunload
       * 在移动端靠谱（iOS 不一定给 unload 机会）。
       * R3362（R3359 审-P2）：普通 fetch 在 hidden/关页时可能被
       * 浏览器直接掐断——keepalive:true 让请求熬过页面隐藏。
       * R77：回前台（visible）改成探云端版本——多设备同步的行业
       * 口径是「前台即同步」，只推不问等于另一台改了档案这台永远
       * 不知道（用户实测：Chrome 刷新多次不更新）。pageshow 补
       * iOS Safari 的 back-forward 缓存回场。 */
      document.addEventListener('visibilitychange', function () {
        if (!_creds()) return;
        if (document.visibilityState === 'hidden') _push(false, true);
        else _autoSyncCheck('focus');
      });
      window.addEventListener('pageshow', function () {
        _autoSyncCheck('back');
      });
      /* 云端形态探测：libsql=生产态；local=本机兜底（明说）。 */
      api('/api/account/status', { silent: true }).then(function (r) {
        _backend = (r && r.backend) || '';
        /* R3362（R3360 审-P2）：半配状态（只配 URL 或 token 之一）
         * 此前显示「云端已接」而全请求 401——issue 原样上屏点名。 */
        _issue = (r && r.issue) || '';
        _acctRender();
      }).catch(function () { _acctRender(); });
      _acctRender();
      /* R109：登录/注册分段、性别钮、主操作与退出等账号控件处理器
       * 已在上方同步挂完。head click-ahead 捕获器读到这个标记后，
       * 后续点击直接交给真实处理器。 */
      window.__acctReady = true;
      /* R3372-P0-1b：pending 真消费——上次后台 keepalive 推被
       * 跳过时留下标记；开页有凭据就补推一份全量，不让云端
       * 停在旧包（此前 pending 只写不读=死代码，云端永远补不回）。 */
      try {
        if (localStorage.getItem(_PEND_KEY) === '1' && _creds()) {
          _push(false, false);
        }
      } catch (eP2) {}
      /* R77：开页探一次云端——登录/注册那一次 _pull 之后，别处
       * 又改过档案的话，这一次开页比对就能发现并拉回（用户实测
       * 「Chrome 刷新好多次都不更新」的根因：拉回只挂在登录上，
       * 已登录的设备开页从不问云端）。延迟一拍，让首屏与状态探测
       * 先画完，不跟首屏抢连接。 */
      setTimeout(function () { _autoSyncCheck('load'); }, 1500);
    })();
    var _imb = document.getElementById('historyImportBtn');
    var _imf = document.getElementById('historyImportFile');
    if (_imb && _imf) {
      _imb.addEventListener('click', function () {
        /* R2500（R143-P2-8）：触屏/微信里导出是文本弹层「贴回导入」——
         * 导入侧同样给文本弹层，闭环对称；桌面端照旧文件选择器。 */
        if (_exportShowOnly()) { _showTextImportModal(_importBackupText); }
        else { _imf.click(); }
      });
      _imf.addEventListener('change', async function () {
        var f = _imf.files && _imf.files[0];
        _imf.value = '';
        if (!f) return;
        /* R2349y（R95-P2-6）：超大文件全量读入会冻结 tab——20MB 上限；
         * version 不校验则未来结构变更会按 v1 静默半导入。 */
        if (f.size > 20 * 1024 * 1024) {
          showToast('备份太大啦，换个小点的试试', 'warn');
          return;
        }
        await _importBackupText(await f.text());
      });
    }
  }
  /* R4945：备份键落盘后同 tab 就地刷新。此前靠 location.reload
   * 拿一致性，代价是用户正在读的结果/正在写的字被云端同步打断；
   * 移动端研究与离线同步口径都要求后台变更直接出现，不强制刷新。 */
  function _refreshImportedViews(keys) {
    keys = keys || [];
    if (!keys.length) return;
    var _has = function (re) {
      return keys.some(function (k) { return re.test(k); });
    };
    try {
      if (_has(/^uiTheme$/)) applyTheme(uiTheme());
    } catch (eT) {}
    try {
      if (_has(/^me(:partner)?$/)) _meFillAll();
    } catch (eMF) {}
    try {
      if (_has(/^remind:/) || _has(/^notify:time$/)) {
        _remindTimeSyncUi();
        _remindSyncToggles();
      }
    } catch (eRS) {}
    /* 首页/账号高频面按最新键重画。导入是低频大动作，宁可多刷新
     * 几张便宜卡，也不漏掉用户眼前那张。 */
    try { _renderMeStrip(); } catch (eMS) {}
    try { renderCheckin(todayIso()); } catch (eRC) {}
    try { _chatChipsPersonalize(); } catch (eCP) {}
    try { _renderBirthdayBanner(); } catch (eBB) {}
    try {
      var _ldp = loadDaily();
      if (_ldp && _ldp.catch) _ldp.catch(function () {});
    } catch (eLD) {}
    try { if (window.__acctRender) window.__acctRender(); } catch (eAR) {}
    try { if (window.__xmMemRender) window.__xmMemRender(); } catch (eMR) {}
    /* 隐藏叶页下次进入时 showView 本就会重渲；只把用户眼前这张
     * 立刻跟上，避免后台/import 完成后页面忽然大面积跳动。 */
    var _av = document.querySelector('.view.active');
    var _avid = _av ? _av.id : '';
    try { if (_avid === 'view-moodweek') _renderMoodWeek(); } catch (eMW) {}
    try { if (_avid === 'view-mantra') _renderMantraBook(); } catch (eMB) {}
    try { if (_avid === 'view-qian') _renderQian(); } catch (eQN) {}
    try { if (_avid === 'view-ansb') _renderAnsb(); } catch (eAB) {}
    try { if (_avid === 'view-muyu') _renderMuyu(); } catch (eMY) {}
    try { if (_avid === 'view-mochi') _renderMochi(); } catch (eMC) {}
    try { if (_avid === 'view-tarot') _tarotLandingCard(); } catch (eTR) {}
    try {
      if (_avid === 'view-hehun') {
        var _hhp = _hhDailyRender();
        if (_hhp && _hhp.catch) _hhp.catch(function () {});
      }
    } catch (eHH) {}
  }
  /* R2500（R143-P2-8）：备份导入主路径抽成文本入口——文件读入与
   * 粘贴弹层共用。 */
  async function _importBackupText(_txt, _opt) {
        /* R3363-P1-1：wipe 墓碑——拉回/导入在途时用户点「忘掉
         * 我的数据」，落地写键前必须重看墓碑，不然已擦键复活。 */
        var _wipe0 = null;
        try { _wipe0 = localStorage.getItem('wipeAt'); } catch (eW0) {}
        /* R3363-P1-2：_opt.changed={键:快照值}——拉回发起时拍的
         * 本机值；落地发现键在途被改过，保住本机新值不盖。 */
        var _changed = (_opt && _opt.changed) || null;
        var _kept = [];
        var _writtenKeys = [];
        var bundle = null;
        try { bundle = JSON.parse(_txt); } catch (ePJ) {}
        if (bundle && bundle.kind === 'backup' && bundle.version === 1) {
          /* ok */ } else if (bundle && bundle.kind === 'backup') {
          showToast('这版备份格式不认识；请用最新版小满重新保存一份再试', 'warn');
          return;
        } else if (bundle) {
          showToast('这不是小满的备份文件', 'error');
          return;
        } else {
          /* R3320-P1-1②：解析失败与传输失败分说——JSON 都读不出来
           * 才说「读不懂」，网络断不能背这个锅。 */
          showToast('备份内容没贴全——请从开头到结尾原样整段贴进来',
            'error');
          return;
        }
        try {
          /* R3363-P1-1：写键前重看墓碑——在途期间本机刚 wipe
           * 过就不能落，已擦键复活=「忘掉」承诺破洞。 */
          try {
            if (localStorage.getItem('wipeAt') !== _wipe0) {
              showToast('刚忘掉过，这份备份没有恢复', 'warn');
              return;
            }
          } catch (eW1) {}
          var local = bundle.browser || {};
          /* R3448（审-P1）：族墓碑——某族在 exported_at 之后被忘掉
           * 过，这份旧备份里该族的键不落盘（静默复活=忘掉假承诺）。
           * 墓比包新才拦，包比墓新照旧进（用户后来又攒了新数据）。 */
          var _mwts = {};
          try {
            var _mwe = Date.parse(bundle.exported_at || '') || 0;
            _MEM_GROUPS.forEach(function (gg) {
              var _mt = 0;
              try {
                _mt = +(localStorage.getItem('memwipe:' + gg.id) || 0);
              } catch (eMT) {}
              if (_mt && _mwe && _mt > _mwe) _mwts[gg.id] = gg;
            });
          } catch (eMWL) {}
          var _mwSkipped = 0;
          Object.keys(local).forEach(function (k) {
            /* 只收认识的键——备份文件是用户可控输入，不写任意键 */
            /* R2349t（R87-P1-1）：checkin: 值直拼 innerHTML——值域
             * 收进词表白名单（词表外的签名存进来也是炸渲染的脏值）；
             * 键名限长——「checkin:」+8000 字符键此前照存。 */
            /* R2349y（R95-P2-1）：checkinCeleb:/ret_tip 导得出导不回
             * ——收进白名单。 */
            /* R3314（R3310-P1）：备份导出含心情/仪式/足迹全家桶，导入
             * 侧白名单此前只有老键族——mood/moodlv/moodjar/journal/
             * ritual/usage/read:scroll/rlast/chat:events/notify:time/
             * returnBannerDismissed 全被静默丢弃=换机丢档。补齐并逐族
             * 做形状校验（备份文件是用户可控输入，校验口径与导出对齐）。 */
            /* R3329（审-P1）：futureLetters/pilePick:/weeklyLetter:/
             * monthlyLetter: 导得出导不回——换机丢信丢选堆。补齐
             * 白名单并逐族做形状校验（用户可控输入）。 */
            /* R3336（审-中）：checkinBuff: 导得出导不回（静默丢 buff）
             * + wishfulfilled（成真集）+ futureLetters:corrupt 收编，
             * 逐族形状校验。 */
            /* R3339（审-低）：voiceMode 是下线死键——白名单收它等于
             * 旧备份往本机种死数据，剔除。 */
            /* R3350：mantraFav（咒语册）同族收编——导得出也要导得回。 */
            /* R3351（审-P1）：couple:/shred: 同族收编——合拍交集与
             * 碎纸计数换机不再静默丢。 */
            /* R3354（审-P1）：chatTranscript 族同收编——导得出
             * 导不回，换机聊天记录静默丢。(:|$) 同时覆盖裸键。 */
            /* R3372-P2-2：导入白名单同样收敛到共享 _DATA_RE——
             * remind: 前缀、uiTheme 等口径与导出/清扫一致；
             * _NO_BACKUP_RE 拦死键/会话锚不被旧备份复活。 */
            /* R3421-P1-3（审）：8192B 一刀闸把写侧合法的聊天记录
             * （50 条×2000 字 ≈ 100KB）整键静默丢——chatTranscript
             * 族走 120KB 独立上限，其它键仍 8KB 防种大值。 */
            var _cap = (k.indexOf('chatTranscript') === 0)
              ? 120000 : 8192;
            if (!_DATA_RE.test(k) || _NO_BACKUP_RE.test(k) ||
                k.length > 64 ||
                typeof local[k] !== 'string' || local[k].length >= _cap) {
              return;
            }
            /* R3448（审-P1）：族墓碑过滤——这份旧备份落在某族被
             * 忘掉之前打的包，该族键一律不落。 */
            var _mwHit = false;
            for (var _wg in _mwts) {
              if (_mwts[_wg].re.test(k)) { _mwHit = true; break; }
            }
            if (_mwHit) { _mwSkipped++; return; }
            /* 值域校验（脏值不落库）：
             * mood:<date>=0-3；moodlv:<date> 与 mood:lv=g/l；
             * moodjar:total/unlocked=非负整数；ritual:<date>=1；
             * usage:v/d:=非负整数/1；rlast/usage:first/returnBannerDismissed
             * =日期；read:scroll:*=非负整数；notify:time=HH:MM；
             * chat:events=JSON 数组。 */
            var _v = local[k];
            /* R3328（审-低）：mood:dream:* 是自由文本梦境随记——
             * 被 mood: 值校验 ^[0-3]$ 误杀，排除本检查。 */
            if (k.indexOf('mood:') === 0 && k !== 'mood:lv' &&
                k.indexOf('mood:dream:') !== 0 &&
                !/^[0-3]$/.test(_v)) return;
            /* R3328（审-低）：mood:dream 值只限长——形状已由
             * 键尾日期校验担。 */
            if (k.indexOf('mood:dream:') === 0 && _v.length > 500) return;
            /* R3328（审-中）：checkin:goal（周目标数；R124 起 0 是
             * 明确退出偏好）与 checkin:goal-celebrated:<date>（里程碑
             * 已弹标）在导出白名单里却被日期尾段+词表校验误杀——
             * 单独形态放行。 */
            if (k === 'checkin:goal' &&
                !(/^\d{1,2}$/.test(_v) && +_v >= 0 && +_v <= 30)) return;
            if (k.indexOf('checkin:goal-celebrated:') === 0 &&
                (!/^\d{4}-\d{2}-\d{2}$/.test(k.slice(24)) ||
                 _v !== '1')) return;
            if ((k === 'mood:lv' || k.indexOf('moodlv:') === 0) &&
                !/^[gl]$/.test(_v)) return;
            if (k.indexOf('moodjar:') === 0 && !/^\d+$/.test(_v)) return;
            if (k.indexOf('ritual:') === 0 &&
                (!/^\d{4}-\d{2}-\d{2}$/.test(k.slice(7)) || _v !== '1'))
              return;
            if (k.indexOf('usage:v:') === 0 && !/^\d+$/.test(_v)) return;
            if (k.indexOf('usage:d:') === 0 &&
                (!/^\d{4}-\d{2}-\d{2}$/.test(k.slice(8)) || _v !== '1'))
              return;
            if (k === 'usage:first' &&
                !/^\d{4}-\d{2}-\d{2}$/.test(_v)) return;
            if (k.indexOf('rlast:') === 0 &&
                !/^\d{4}-\d{2}-\d{2}$/.test(_v)) return;
            if (k.indexOf('read:scroll:') === 0 && !/^\d+$/.test(_v)) return;
            /* R3329（审-P3）：HH:MM 形状过了 99:99 也过——补范围闸
             *（写处同闸）。 */
            if (k === 'notify:time' &&
                (!/^\d{2}:\d{2}$/.test(_v) || +_v.slice(0, 2) > 23 ||
                 +_v.slice(3) > 59)) return;
            /* R3329：新族形状校验——信：数组+id≤32/text≤1024/双日期
             * ISO/opened bool；堆：键尾日期+{i∈0-2,d.name≤64,r≤500}；
             * 周/月信已弹标：键尾 YYYY-MM 或 YYYY-MM(-DD)+值 '1'。 */
            /* R120：tr:collect:<owner> 是永久牌册账本——对象最多
             * 78 张，牌名限长，值必须是首次点亮日期；脏备份不得种卡。 */
            if (k.indexOf('tr:collect:') === 0) {
              try {
                var _tcImp = _tarotCollectionClean(JSON.parse(_v));
                var _tcRaw = JSON.parse(_v);
                if (!( _tcRaw && typeof _tcRaw === 'object' &&
                       !Array.isArray(_tcRaw)) ||
                    Object.keys(_tcRaw).length > 78 ||
                    Object.keys(_tcImp).length !== Object.keys(_tcRaw).length) {
                  return;
                }
              } catch (eTCI) { return; }
            }
            if (k === 'futureLetters') {
              try {
                var _fa = JSON.parse(_v);
                if (!Array.isArray(_fa) || _fa.length > 50) return;
                var _fok = _fa.every(function (lt) {
                  if (!lt || typeof lt !== 'object' ||
                      typeof lt.id !== 'string' || lt.id.length > 32 ||
                      typeof lt.text !== 'string' ||
                      lt.text.length > 1024 ||
                      !/^\d{4}-\d{2}-\d{2}$/.test(lt.deliver || '') ||
                      !/^\d{4}-\d{2}-\d{2}$/.test(lt.created || '')) {
                    return false;
                  }
                  /* R3431-残余（审）：opened 缺省/0-1 容忍——
                   * 严格 bool 一条不符整键拒收=静默丢全量信；
                   * 就地归一化为 true/false。 */
                  if (lt.opened !== true && lt.opened !== false) {
                    lt.opened = !!lt.opened;
                  }
                  return true;
                });
                if (!_fok) return;
              } catch (eFA) { return; }
            }
            if (k.indexOf('pilePick:') === 0) {
              if (!/^\d{4}-\d{2}-\d{2}$/.test(k.slice(9))) return;
              try {
                var _po = JSON.parse(_v);
                if (!_po || typeof _po !== 'object') return;
                var _pok = Object.keys(_po).every(function (tpc) {
                  var e2 = _po[tpc];
                  return e2 && typeof e2 === 'object' &&
                    (e2.i === 0 || e2.i === 1 || e2.i === 2) &&
                    e2.d && typeof e2.d.name === 'string' &&
                    e2.d.name.length <= 64 &&
                    (!e2.r || (typeof e2.r === 'string' &&
                     e2.r.length <= 500));
                });
                if (!_pok) return;
              } catch (ePA) { return; }
            }
            /* R3336（审-中）：checkinBuff:<date>={d,n}、wishfulfilled=
             * 成真集数组、futureLetters:corrupt=裸串只限长。 */
            if (k.indexOf('checkinBuff:') === 0) {
              if (!/^\d{4}-\d{2}-\d{2}$/.test(k.slice(12))) return;
              try {
                var _bo = JSON.parse(_v);
                if (!_bo || typeof _bo !== 'object' ||
                    typeof _bo.d !== 'string' || _bo.d.length > 8 ||
                    !(parseInt(_bo.n, 10) >= 1 && parseInt(_bo.n, 10) <= 9))
                  return;
              } catch (eBO) { return; }
            }
            if (k === 'wishfulfilled') {
              try {
                var _wa = JSON.parse(_v);
                if (!Array.isArray(_wa) || _wa.length > 30) return;
                var _wok = _wa.every(function (_we) {
                  return _we && typeof _we === 'object' &&
                    typeof _we.t === 'string' && _we.t.length <= 60 &&
                    (!_we.c || (typeof _we.c === 'string' && _we.c.length <= 8));
                });
                if (!_wok) return;
              } catch (eWA) { return; }
            }
            /* R3350：mantraFav=咒语册数组——[{t≤40, d:YYYY-MM-DD,
             * ts:number}]，同 wishfulfilled 族逐字段校验。 */
            if (k === 'mantraFav') {
              try {
                var _ma = JSON.parse(_v);
                if (!Array.isArray(_ma) || _ma.length > 40) return;
                var _mok = _ma.every(function (_me) {
                  return _me && typeof _me === 'object' &&
                    typeof _me.t === 'string' && _me.t.length <= 40 &&
                    /^\d{4}-\d{2}-\d{2}$/.test(_me.d || '') &&
                    typeof _me.ts === 'number';
                });
                if (!_mok) return;
              } catch (eMA) { return; }
            }
            if ((k.indexOf('weeklyLetter:') === 0 ||
                 k.indexOf('monthlyLetter:') === 0) && _v !== '1') return;
            if (k.indexOf('weeklyLetter:') === 0 &&
                !/^\d{4}-\d{2}-\d{2}$/.test(k.slice(13))) return;
            if (k.indexOf('monthlyLetter:') === 0 &&
                !/^\d{4}-\d{2}$/.test(k.slice(14))) return;
            /* R3351（审-P1）：couple:shared={ck≤128,shared日期数组
             * ≤400,total非负整数}；couple:syncts=数字戳；
             * shred:<date>=非负整数计数。 */
            if (k === 'couple:shared') {
              try {
                var _co = JSON.parse(_v);
                if (!_co || typeof _co !== 'object' ||
                    typeof _co.ck !== 'string' || _co.ck.length > 128 ||
                    !Array.isArray(_co.shared) || _co.shared.length > 400 ||
                    !_co.shared.every(function (d) {
                      return /^\d{4}-\d{2}-\d{2}$/.test(d); }) ||
                    !(Number.isInteger(_co.total) && _co.total >= 0))
                  return;
              } catch (eCO) { return; }
            }
            if (k === 'couple:syncts' && !/^\d+$/.test(_v)) return;
            if (k.indexOf('shred:') === 0 &&
                (!/^\d{4}-\d{2}-\d{2}$/.test(k.slice(6)) ||
                 !/^\d{1,4}$/.test(_v))) return;
            /* R3354（审-P1）：chatTranscript:<sid>/裸键=消息数组
             * [{r:'me'|'ai',t≤2000,a?{view≤24,label≤40,anchor≤16}}]
             * ≤50 条（与 _chatTsSave 写出口径）；:lastsid=≤64 串。 */
            if (k === 'chatTranscript:lastsid' && _v.length > 64) return;
            if (k === 'chatTranscript' ||
                (k.indexOf('chatTranscript:') === 0 &&
                 k !== 'chatTranscript:lastsid')) {
              try {
                var _ta = JSON.parse(_v);
                if (!Array.isArray(_ta) || _ta.length > 50) return;
                var _tok = _ta.every(function (_tm) {
                  return _tm && typeof _tm === 'object' &&
                    (_tm.r === 'me' || _tm.r === 'ai') &&
                    typeof _tm.t === 'string' && _tm.t.length <= 2000 &&
                    (!_tm.a || (typeof _tm.a === 'object' &&
                      typeof _tm.a.view === 'string' &&
                      _tm.a.view.length <= 24 &&
                      typeof _tm.a.label === 'string' &&
                      _tm.a.label.length <= 40 &&
                      (!_tm.a.anchor ||
                        (typeof _tm.a.anchor === 'string' &&
                         _tm.a.anchor.length <= 16))));
                });
                if (!_tok) return;
              } catch (eTS) { return; }
            }
            if (k === 'returnBannerDismissed' &&
                !/^\d{4}-\d{2}-\d{2}$/.test(_v)) return;
            /* R126：账号保留提示关闭态只是一次性布尔偏好；
             * 脏值不得借备份复活成永久关闭或反复弹出。 */
            if (k === 'acctCareDismissed' && _v !== '1') return;
            if (k === 'chat:events') {
              try { if (!Array.isArray(JSON.parse(_v))) return; }
              catch (eCE) { return; }
            }
            /* R3339（审-中）：chat:topics/chat:cards 同族裸数组键零
             * 校验——'garbage-not-json' 实测原样落库还随导出再打包。
             * 照 chat:events 同款 JSON+Array 门禁。 */
            if (k === 'chat:topics' || k === 'chat:cards') {
              try { if (!Array.isArray(JSON.parse(_v))) return; }
              catch (eTC) { return; }
            }
            /* R2349y（R95-P3-1）：日期后缀键不做形状校验会收进
             * 「checkin:hello-world」这种脏格（伪造未来日永不进 GC）。
             * 三类日期键的尾段必须是合法 YYYY-MM-DD。 */
            var _dsfx = (k.indexOf('checkin:') === 0 &&
                         k !== 'checkin:goal' &&
                         k.indexOf('checkin:goal-celebrated:') !== 0)
              ? k.slice(8)
              : k.indexOf('dailyRevealed:') === 0 ? k.slice(14)
              : k.indexOf('checkinCeleb:') === 0
                ? k.slice(k.lastIndexOf(':') + 1)
              : k.indexOf('mood:dream:') === 0 ? k.slice(11)
              : k.indexOf('mood:') === 0 && k !== 'mood:lv' ? k.slice(5)
              : k.indexOf('moodlv:') === 0 ? k.slice(7)
              : k.indexOf('journal:') === 0 ? k.slice(8)
              /* R3404-P3：qian 族日期键此前不在形状闸——
               * 「qian:垃圾」导入即永久留底（非日期尾永不进 GC），
               * 「qian:9999-99-99」伪未来日照样入库。qian:<date>/
               * qian:t:<date>/qian:love:<date> 都是尾段日期，
               * 同 checkinCeleb 口径取末段比。 */
              : k.indexOf('qian:') === 0 &&
                k !== 'qian:hist' && k !== 'qian:fact'
                ? k.slice(k.lastIndexOf(':') + 1)
              : k.indexOf('shred:') === 0 ? k.slice(6)
              : null;
            /* R3421-P2-2（审）：格式过了 9999-99-99/02-30 类伪日期
             * 仍入库且永不进 GC——格式闸后加回环校验，伪日期拒。 */
            if (_dsfx !== null) {
              if (!/^\d{4}-\d{2}-\d{2}$/.test(_dsfx)) return;
              var _dd = new Date(_dsfx + 'T00:00:00Z');
              var _rt = isFinite(_dd.getTime())
                ? _dd.toISOString().slice(0, 10) : '';
              if (_rt !== _dsfx) return;
            }
            /* R3404-P3：qian 非日期键值形状——hist 必须是数组、
             * fact 必须是 {d,t} 形，防任意串入库再回放。 */
            if (k === 'qian:hist') {
              try { if (!Array.isArray(JSON.parse(_v))) return; }
              catch (eQH) { return; }
            }
            if (k === 'qian:fact') {
              try {
                var _qf = JSON.parse(_v);
                if (!_qf || typeof _qf.d !== 'string' ||
                    typeof _qf.t !== 'string') return;
              } catch (eQF) { return; }
            }
            if (k.indexOf('checkin:') === 0 &&
                k !== 'checkin:goal' &&
                k.indexOf('checkin:goal-celebrated:') !== 0 &&
                CHECKIN_OPT_POOL.indexOf(local[k]) < 0 &&
                !CHECKIN_FEEDBACK[local[k]]) {
              return;
            }
            /* R2349y（R95-P3-7）：visits/hlask 值形状校验——
             * 任意字符串入库会让计数虚高。 */
            if (k === 'visits' &&
                !/^\d{4}-\d{2}-\d{2}(,\d{4}-\d{2}-\d{2})*$/
                  .test(local[k])) return;
            if (k === 'hlask') {
              try { if (!Array.isArray(JSON.parse(local[k]))) return; }
              catch (eH) { return; }
            }
            if (k.indexOf('checkinCeleb:') === 0 && local[k] !== '1') return;
            /* R2349y（R95-P3-3）：me*.n 导入绕过 _meNickClean——
             * 脏昵称入库。解析+净化后再落。 */
            if (k === 'me' || k === 'me:partner') {
              try {
                var _mo = JSON.parse(local[k]);
                if (!_mo || typeof _mo !== 'object') return;
                _mo.n = _meNickClean(_mo.n);
                local[k] = JSON.stringify(_mo);
              } catch (eMe) { return; }
            }
            /* R2508（审-P2-1）：wishbottle 还原也要过形状校验——
             * 归一化 {t,c,ts}，脏 JSON/脏字段不直接落库（渲染层
             * 虽有 esc()，形状闸与 me 同款收口更稳）。 */
            if (k === 'wishbottle') {
              try {
                var _wo = JSON.parse(local[k]);
                if (!_wo || typeof _wo !== 'object') return;
                /* R3420-P0-3：ny 封愿透传——原重建 {t,c,ts} 把跨年
                 * 愿望剥掉；ny-only 瓶（只封愿没普愿，R3417 合法
                 * 形态）被 !t 整条拒收。 */
                /* R3431-P3-8（审）：year=0/负/远年透传 → 「0年」恒
                 * ≤今年被判成立即启封。年份须在[今年,明年]区间，
                 * 界外的愿整个丢（包括只剩 ny 没正文的瓶）。 */
                var _nyY = +(_wo.ny && _wo.ny.year) || 0;
                var _ty = new Date().getFullYear();
                var _ony = (_wo.ny && typeof _wo.ny === 'object' &&
                  typeof _wo.ny.t === 'string' && _wo.ny.t &&
                  _nyY >= _ty && _nyY <= _ty + 1)
                  ? { t: String(_wo.ny.t).slice(0, 40),
                      c: String(_wo.ny.c || '跨年').slice(0, 16),
                      ts: +_wo.ny.ts || Date.now(),
                      year: _nyY,
                      opened: _wo.ny.opened ? 1 : 0 }
                  : null;
                _wo = { t: String(_wo.t || '').slice(0, 200),
                        c: String(_wo.c || '小秘密').slice(0, 16),
                        ts: +_wo.ts || Date.now() };
                if (_ony) _wo.ny = _ony;
                if (!_wo.t) {
                  if (!_ony) return;
                  delete _wo.t;
                }
                local[k] = JSON.stringify(_wo);
              } catch (eW) { return; }
            }
            /* R3363-P1-2：拉回在途窗口里本机改过的键保住——
             * 快照值 ≠ 现值（或快照里没有这条=在途新建的），
             * 且现值与云端值不同时，留本机不盖。 */
            if (_changed) {
              try {
                var _cur = window.localStorage.getItem(k);
                var _had = Object.prototype.hasOwnProperty
                  .call(_changed, k);
                if ((_had ? _cur !== _changed[k] : _cur !== null) &&
                    _cur !== local[k]) {
                  _kept.push(k);
                  return;
                }
              } catch (eD) {}
            }
            /* R120：牌册账本导入做并集——旧备份整表覆盖会把
             * 本机后来点亮的牌抹掉；同牌保留更早的首次点亮日。
             * 键尾的旧 owner 不原样落地，统一并入当前 owner。 */
            if (k.indexOf('tr:collect:') === 0) {
              try {
                _tarotCollectionMergeInto(JSON.parse(local[k]));
                _writtenKeys.push(_tarotCollectionKey());
              } catch (eTCM) {}
              return;
            }
            /* R3363-P2-15：visits 导入做集合并集——整表覆盖会丢
             * 本机独有的来访日、「第 N 次开铺」计数可倒退。 */
            if (k === 'visits') {
              try {
                var _vs = {};
                String(window.localStorage.getItem('visits') || '')
                  .split(',').forEach(function (d) {
                    if (d) _vs[d] = 1;
                  });
                String(local[k]).split(',').forEach(function (d) {
                  if (d) _vs[d] = 1;
                });
                local[k] = Object.keys(_vs).sort().join(',');
              } catch (eV) {}
            }
            try {
              window.localStorage.setItem(k, local[k]);
              _writtenKeys.push(k);
            } catch (e) {}
          });
          /* R34（用户实测「刷新时功能区出现小空隙、多刷几次又没了」）：
           * 拉回把 me 写进本机后立刻重判生辰副卡显隐。此前要等日卡
           * 下一次重渲（实测约 1.5s 后才发生），这期间 195px 的表单
           * 一直挂着、把功能区顶在错位位置，等它消失时整页回跳。
           * 数据到了就同步显隐，不等下一帧。 */
          try { if (typeof window.__syncDailyAsk === 'function') window.__syncDailyAsk(); } catch (eDA) {}
          try { _refreshImportedViews(_writtenKeys); } catch (eRV) {}
          /* R3372-低-3：白名单过了但形状校验没过的键此前静默丢
           * ——合法数据被误杀用户零感知。回读比对数出真实丢弃数
           * 进完成提示（visits 是并集合并不算丢，_kept 保键不算丢）。 */
          var _dropN = 0;
          Object.keys(local).forEach(function (k) {
            /* R3421-P1-3：dropN 复核走同款上限——不再把合法
             * transcript 算进「没认出来跳过」。 */
            var _cap2 = (k.indexOf('chatTranscript') === 0)
              ? 120000 : 8192;
            if (!_DATA_RE.test(k) || _NO_BACKUP_RE.test(k) ||
                k.length > 64 || typeof local[k] !== 'string' ||
                local[k].length >= _cap2) return;
            if (k === 'visits' || k.indexOf('tr:collect:') === 0 ||
                _kept.indexOf(k) >= 0) return;
            try {
              if (window.localStorage.getItem(k) !== local[k]) _dropN++;
            } catch (eDK) {}
          });
          var n = 0, _nThr = 0;
          /* R2349y（R95-P3-5）：records 含非 dict 元素时后端
           * list[dict] 整体 422——本地键已写入才报失败，口径误导。
           * 先过滤掉。 */
          var _recs = (bundle.records || []).filter(function (r) {
            return r && typeof r === 'object' && !Array.isArray(r);
          });
          var _impBody = { records: _recs.slice(0, 500) };
          /* R2400（R138-P1-3 跟进）：备份包带的研究线程/手记同样
           * 回灌——此前只认 records 被静默丢掉。形状收敛与 records 同款。 */
          var _thr = (bundle.threads || []).filter(function (t) {
            return t && typeof t === 'object' && !Array.isArray(t);
          });
          /* R3363-P1-1：服务端台账段同受墓碑约束——拉回在途时
           * wipe 过的，records/favorites 也不再回灌进库。 */
          try {
            if (localStorage.getItem('wipeAt') !== _wipe0) {
              showToast('刚忘掉过，这份备份没有恢复', 'warn');
              return;
            }
          } catch (eW2) {}
          if (_recs.length || _thr.length) {
            /* R3320-P1-1①：单次 POST 撞服务端 512KB 体界——
             * ~11 条排盘记录即 413「读不懂」。按 ~280KB 分批顺发，
             * 端点幂等去重可安全分片；threads 随首批走。 */
            var _CHUNK = 280 * 1024;
            var _batches = [], _cur = [], _curSize = 0;
            _recs.slice(0, 500).forEach(function (r) {
              var _rs = JSON.stringify(r).length + 1;
              if (_cur.length && _curSize + _rs > _CHUNK) {
                _batches.push(_cur); _cur = []; _curSize = 0;
              }
              _cur.push(r); _curSize += _rs;
            });
            if (_cur.length) _batches.push(_cur);
            var _newRecs = [];
            for (var _bi = 0; _bi < _batches.length; _bi++) {
              var _impBody = { records: _batches[_bi] };
              const rj = await postJSON('/api/paipan/history/import', _impBody);
              n += (rj.imported || 0);
              if (Array.isArray(rj.new_records)) {
                _newRecs = _newRecs.concat(rj.new_records);
              }
            }
            /* R3339（审-中）：threads 独立分批——此前挂首个 records
             * 批裸发，肥线程包破 512KB → 首个 POST 413 连坐全丢
             * （实测台账恒 0）；且 .slice(0,50) 让 51+ 线程静默丢尾。
             * 同 _CHUNK 字节预算 + schema 50 条/批双闸，批失败计数
             * 不连坐 records。单线程超预算计 skipped 不硬发。 */
            var _thrSkipped = 0;
            if (_thr.length) {
              var _tb = [], _tCur = [], _tSize = 0;
              _thr.forEach(function (t) {
                var _ts = JSON.stringify(t).length + 1;
                if (_ts > _CHUNK) { _thrSkipped++; return; }
                if (_tCur.length &&
                    (_tCur.length >= 50 || _tSize + _ts > _CHUNK)) {
                  _tb.push(_tCur); _tCur = []; _tSize = 0;
                }
                _tCur.push(t); _tSize += _ts;
              });
              if (_tCur.length) _tb.push(_tCur);
              for (var _ti2 = 0; _ti2 < _tb.length; _ti2++) {
                try {
                  const rtj = await postJSON('/api/paipan/history/import',
                    { records: [], threads: _tb[_ti2] });
                  _nThr += (rtj.threads_imported || 0);
                  _thrSkipped += (rtj.threads_truncated || 0);
                } catch (eTI) { _thrSkipped += _tb[_ti2].length; }
              }
            }
            /* R2400（R127-P2-5）：导入回灌详情——后端返回新行
             * {id,ts,name,type}，按去重键（与后端同口径截断）匹配
             * 本地 bundle 行，把完整 req/result 写进镜像详情——
             * Render 清盘后点开留档依旧有完整排盘。 */
            if (n && _newRecs.length) {
              var _mmI = _phMirrorLoad();
              var _byKey = {};
              _recs.forEach(function (r) {
                /* R2500（R143-P2-7/B1）：同 (ts,name,type) 两条不同内容
                 * 后端留第一条——本地 _byKey 也要先胜者后跳过，不然被
                 * 跳行的内容会错装到保留行的 id 上。 */
                var _bk = String(r.ts || '').slice(0, 32) + '|' +
                          String(r.name || '').slice(0, 200) + '|' +
                          String(r.type || '');
                if (!_byKey[_bk]) _byKey[_bk] = r;
              });
              _newRecs.forEach(function (nr) {
                var _row = _byKey[String(nr.ts || '') + '|' +
                                  String(nr.name || '') + '|' +
                                  String(nr.type || '')];
                if (_row) {
                  _phMirrorDetail(_mmI, {
                    id: nr.id, ts: String(nr.ts || ''),
                    name: String(nr.name || ''),
                    question: String(_row.question || '').slice(0, 200) || null,
                    type: String(nr.type || ''),
                    req: _row.req || {}, result: _row.result || {} });
                }
              });
              _phMirrorSave(_mmI);
            }
          }
          /* R2349t（R87-P1-3）：favorites 回灌——POST 端幂等去重
           * 已具备（INSERT OR IGNORE + 同键查重）。 */
          if (Array.isArray(bundle.favorites) && bundle.favorites.length) {
            var _fvN = 0, _fvBad = 0;
            for (var _fi = 0; _fi < bundle.favorites.length && _fi < 500; _fi++) {
              var _fv = bundle.favorites[_fi];
              if (!_fv || typeof _fv !== 'object') { _fvBad++; continue; }
              try {
                await postJSON('/api/favorites', {
                  type: String(_fv.type || 'misc').slice(0, 32),
                  ref_id: String(_fv.ref_id || '').slice(0, 64),
                  title: String(_fv.title || '').slice(0, 200) });
                _fvN++;
              } catch (eFI) { _fvBad++; }
            }
          }
          /* R3369（审-P1-3）：孤儿手记回灌——逐条 POST orphan:true，
           * 服务端按 claim+method 幂等去重，重灌不翻倍。 */
          /* R3369（审-P1-3）：孤儿手记回灌——逐条 POST orphan:true，
           * 服务端按 claim+method 幂等去重，重灌不翻倍。
           * R31-B：全部静默 + 撞写入闸即停 + 失败聚合成一句。
           * 演示站写入关闭时逐条重试，会把同一句「只能看不能改」
           * 弹成 172 个 toast（用户实测）。 */
          var _nOrph = 0, _orphBad = 0, _orphGate = false;
          if (Array.isArray(bundle.orphan_claims) &&
              bundle.orphan_claims.length) {
            for (var _oi = 0;
                 _oi < bundle.orphan_claims.length && _oi < 200; _oi++) {
              var _oc = bundle.orphan_claims[_oi];
              if (!_oc || typeof _oc !== 'object' || !_oc.claim) {
                _orphBad++; continue;
              }
              try {
                await postJSON('/api/threads', {
                  kind: String(_oc.kind || 'note').slice(0, 32),
                  claim: String(_oc.claim || '').slice(0, 2000),
                  method: String(_oc.method || 'backup-import')
                    .slice(0, 200),
                  confidence: _oc.confidence || null,
                  orphan: true }, { silent: true });
                _nOrph++;
              } catch (eOC) {
                _orphBad++;
                var _em = String((eOC && eOC.message) || eOC || '');
                if (_em.indexOf('只能看') >= 0 ||
                    _em.indexOf('演示') >= 0) { _orphGate = true; break; }
              }
            }
          }
          if (_orphGate) {
            showToast('这是公开演示站，手记恢复功能关掉了；' +
              '换到能保存的环境再试一次', 'warn');
          } else if (_orphBad > 0) {
            showToast('有 ' + _orphBad + ' 条手记还没恢复，' +
              '联网后再试一次', 'warn');
          }
          /* R2349y（R95-P2-8/P3-8）：收藏失败条数点名，不再并进
           * 「记录」计数混口径。 */
          /* R2500（R143-P3-11）：线程不并进「记录」计数——口径分说。 */
          _favListInvalidate();
          /* R3363-P2-12：同设备登出→重登同号——记录全被去重
           * （_newRecs 空）时详情面一条不重建，清盘后留档点「查看」
           * 是空的。拉回后按去重键把 bundle 的完整 req/result 补回
           * 镜像详情（_phMirrorDetail 自带 25 条 LRU 帽）。 */
          if (_recs.length) {
            try {
              var _hl = await api('/api/paipan/history?limit=100',
                { silent: true });
              var _idByKey = {};
              ((_hl && _hl.items) || []).forEach(function (it) {
                var _hk = String(it.ts || '') + '|' +
                          String(it.name || '') + '|' +
                          String(it.type || '');
                if (!_idByKey[_hk]) _idByKey[_hk] = it.id;
              });
              if (Object.keys(_idByKey).length) {
                var _mm2 = _phMirrorLoad();
                var _seen2 = {};
                _recs.slice(0, 500).forEach(function (r) {
                  var _bk2 = String(r.ts || '').slice(0, 32) + '|' +
                            String(r.name || '').slice(0, 200) + '|' +
                            String(r.type || '');
                  /* 同去重键先胜者后跳过（与后端同口径），别让被
                   * 跳行的内容错装到保留行的 id 上。 */
                  if (_seen2[_bk2]) return;
                  _seen2[_bk2] = 1;
                  var _sid = _idByKey[String(r.ts || '') + '|' +
                                      String(r.name || '') + '|' +
                                      String(r.type || '')];
                  if (_sid != null) {
                    var _rk = String(_sid) + '|' + String(r.ts || '');
                    if (!(_mm2.details && _mm2.details[_rk])) {
                      _phMirrorDetail(_mm2, {
                        id: _sid, ts: String(r.ts || ''),
                        name: String(r.name || ''),
                        question: String(r.question || '')
                          .slice(0, 200) || null,
                        type: String(r.type || ''),
                        req: r.req || {}, result: r.result || {} });
                    }
                  }
                });
                _phMirrorSave(_mm2);
              }
            } catch (eMR) {}
          }
          var _msg = '恢复好了：找回 ' + n + ' 条记录' +
            (_nThr ? '、' + _nThr + ' 条研究记录' : '') +
            (_fvN ? '、' + _fvN + ' 条收藏' : '') +
            /* R3320-P1-1③：视图其实已就地刷新——「刷新后生效」
             * 是虚惊文案，去掉括号。 */
            '，你的偏好也回来了' +
            /* R3363-P1-2：在途被改键保住本机的条数点名——
             * 静默留本地值用户不知道哪些没跟云端走。 */
            (_kept.length
              ? '；这台设备上还有 ' + _kept.length + ' 条较新的内容，没有覆盖' : '') +
            /* R3339（审-中）：线程批丢/超重如实报——「导到一半断了」
             * 不点名的静默丢尾违背披露纪律。 */
            (_thrSkipped ? '；有 ' + _thrSkipped + ' 条研究记录太大，没有恢复' : '') +
            (_nOrph ? '、' + _nOrph + ' 条散落笔记' : '') +
            (_fvBad ? '；有 ' + _fvBad + ' 条收藏认不出来，没有恢复' : '') +
            /* R3372-低-3：校验丢弃也点名——合法数据被规则误杀
             * 不该静默。 */
            (_dropN ? '；有 ' + _dropN + ' 条内容没认出来，先跳过了' : '') +
            /* R3448（审-P1）：族墓碑拦下的也点名——「忘掉」过的
             * 族从旧备份回来却不吱声=假复活。 */
            (_mwSkipped
              ? '；有 ' + _mwSkipped + ' 条之前删掉过，没有恢复' : '') +
            /* R3372-低-6：聊天会话锚不跟机走——小满记得文字
             * 不记得语境，明说免误解。 */
            '；换设备后，小满会接着聊，之前的聊天语境不会一起带过来';
          showToast(_msg, 'info');
          /* R2349y（R95-P3-9）：批量导入后广播 dirty——其他 tab 的
           * 历史视图就地刷新（原只有单删时发）。
           * R3363-低-17：channel 用完即关，反复拉回不再漏建。 */
          try {
            if (window.BroadcastChannel) {
              var _bc2 = new BroadcastChannel('paipan_history');
              _bc2.postMessage('dirty');
              _bc2.close();
            }
          } catch (eBC2) {}
          /* R3421-P2-4（审）：导入后渲染错误落进外层 catch 会误报
           * 「导到一半断了」（其实导完了）——渲染独立 try 隔离。 */
          try { loadPaipanHistory(); } catch (eLH) {}
        } catch (e) {
          /* R3320-P1-1②：能走到这只剩传输失败——本地偏好与已传
           * 分批都落了，文案说真话不甩「读不懂」。 */
          showToast('偏好已恢复，记录还没恢复完；联网后再点一次',
            'error');
        }
  }
  /* R2500（R143-P2-8）：粘贴导入弹层——与导出文本弹层对称
   * （textarea 可编辑 + 导入按钮）。 */
  function _showTextImportModal(onImport) {
    var _ex2 = document.getElementById('posterModal');
    if (_ex2) { closePosterModal(); if (_ex2.isConnected) _ex2.remove(); }
    var bd = document.createElement('div');
    bd.id = 'posterModal';
    bd.className = 'poster-modal-backdrop';
    _posterTrigger = document.activeElement;
    bd.innerHTML =
      '<div class="poster-modal" role="dialog" aria-modal="true" aria-label="从备份恢复">' +
        '<div class="poster-modal-head">' +
          '<span class="poster-modal-title">从备份恢复</span>' +
          '<button type="button" class="poster-modal-close" aria-label="关闭">×</button>' +
        '</div>' +
        '<div class="poster-modal-body">' +
          '<textarea class="export-modal-ta" aria-label="粘贴备份内容" ' +
            'placeholder="把之前存在备忘录或文件传输助手里的那段备份内容，整段贴进来"></textarea>' +
        '</div>' +
        '<div class="poster-modal-tip">请贴「我的手账备份」那段内容；里面有生辰和昵称，不要贴到公开群里</div>' +
        '<div class="poster-modal-actions">' +
          '<button type="button" class="poster-act" id="importPasteGo">恢复这份备份</button>' +
        '</div>' +
      '</div>';
    document.body.appendChild(bd);
    try {
      history.pushState({
        view: (history.state && history.state.view) || 'home',
        modal: 'poster' }, '');
      window.__modalPushed = true;
    } catch (ePS) {}
    requestAnimationFrame(function () { bd.classList.add('open'); });
    _mainInert(true, bd);
    var _pcc = bd.querySelector('.poster-modal-close');
    _pcc.addEventListener('click', closePosterModal);
    bd.addEventListener('click', function (e) {
      if (e.target === bd) closePosterModal();
    });
    _posterOnKey = function (e) {
      if (e.key === 'Escape' || e.keyCode === 27) closePosterModal();
    };
    document.addEventListener('keydown', _posterOnKey);
    bd.querySelector('#importPasteGo').addEventListener('click', async function () {
      var _v = (bd.querySelector('textarea').value || '').trim();
      if (!_v) { showToast('先把备份内容贴进来再点', 'warn'); return; }
      try { JSON.parse(_v); }
      catch (eJ) { showToast('这段备份不完整，请从开头到结尾原样整段贴进来', 'warn'); return; }
      closePosterModal();
      await onImport(_v);
    });
    _pcc.focus();
  }
  /* R231d（R37-F3）：?view=history 深链/F5 补加载——IIFE 内函数经
   * window 暴露给 showView 的视图钩子。 */
  window.__loadPaipanHistory = loadPaipanHistory;
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', phBind);
  else phBind();
})();
