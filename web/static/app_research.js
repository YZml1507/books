/* R2400（R122-P1-1 下）：古籍域/研究台懒加载 chunk——app.js 里 15 个
 * 研究台 handler（检索/研究/编址/比对/书目/线程/两书对照/概念/读书三子页）
 * 整体搬出主包。app.js 留同名 stub，首次进 ?view=read 或点研究台按钮时
 * _loadResearchJs() 注入本文件，真身覆盖同名 stub。
 * 约束（与 app_poster.js 同款）：
 *  - 只放 read/research 域私有函数；被主域共享的（renderHits/fmtScalar/
 *    humanCite/_SCHEME_CN/_rmMarks/colorAt/busy/fail/paint/esc/api/
 *    postJSON/showToast/guardedCall/val/num/_failField/_dayPick/
 *    activateRsec/activateBssec/_ASCHEME_FIELDS/_threadStatus）留 app.js，
 *    本文件按全局名直接引用（经典脚本共享 window 级变量）。
 *  - 不写模块级 DOM 副作用——本文件在用户已进页后才解析。 */

/* R3264（R52）：古籍阅读进度记忆——切页/关页时自动保存当前节的
 * 滚动位置，下次打开同节回到原位。 */
try {
  if (!window.__readScrollBound) {
    window.__readScrollBound = '1';
    var _saveReadScroll = function () {
      if (window.__lastReadPos && window.__lastReadPos.work != null &&
          window.__lastReadPos.section != null) {
        try {
          localStorage.setItem('read:scroll:' + window.__lastReadPos.work + ':' +
            window.__lastReadPos.section, String(window.scrollY || 0));
        } catch (eS) {}
      }
    };
    window.addEventListener('beforeunload', _saveReadScroll);
    document.addEventListener('visibilitychange', function () {
      if (document.visibilityState === 'hidden') _saveReadScroll();
    });
  }
} catch (eB) {}
/* R2507：爻名真值表共享正则——真实爻名 2–5 爻「性先位后」
 * （九二/六三/…），初/上「位先性后」（初九/上六），乾坤专属
 * 用九/用六。此前 doAddr/doCompare 各持一份反写的拷贝
 * （(初|二|…)(九|六) 把位序搞反），修一处漏一处——收敛成单点。 */
var _YAO_RE = /^(初[九六]|[九六][二三四五]|上[九六]|用[九六])$/;
var _YAO_HINT = '爻位写法不对——填「初九」「九二」…「上六」，或乾坤专属的「用九/用六」';
/* R3215：校勘差异行 humanize——Finding.line() 是日志格式
 *（@偏移 kind work_id='字'），直出像接口日志。译成：
 * 「第12字：底本作「枯」，焦氏易林作「稊」（异文）」。 */
var _CMP_KIND_CN = {
  'preserved-variant': '存异（两本各自的写法，非抄错）',
  'divergent': '异文',
  'orthographic': '字形写法不同',
  'omission': '缺文',
  'addition': '多出的字',
  'same': '相同'
};
function _cmpBookName(wid, citations) {
  var c = (citations || {})[wid];
  if (c) {
    var h = (typeof humanCite === 'function') ? humanCite(c) : c;
    return (h || wid).split(' ')[0].split('[')[0] || wid;
  }
  return wid;
}
function _cmpFindingLine(f, citations) {
  var kind = _CMP_KIND_CN[f.kind] || f.kind || '差异';
  var base = f.base ? '底本作「' + f.base + '」' : '';
  var others = [];
  var ks = Object.keys(f.others || {}).sort();
  for (var i = 0; i < ks.length; i++) {
    others.push(_cmpBookName(ks[i], citations) + '作「' +
      String(f.others[ks[i]]).replace(/^'|'$/g, '') + '」');
  }
  var seg = ['第' + (f.at + 1) + '字', base, others.join('，')]
    .filter(function (x) { return x; }).join('：');
  var note = (f.note || '').replace(/KR\w+/g, function (wid) {
    return _cmpBookName(wid, citations);
  }).replace('长度启发式', '按长度推断').replace('无对应', '对不上');
  return seg + '（' + kind + '）' + (note ? '，' + note : '');
}
/* P1-1：书目「来源」是裸 URL 时只显示库名，不把 codeload 链接
 * 当文案贴出来。 */
function _srcLabel(src) {
  var s = String(src || '');
  /* R3221：非 URL 的内部来源代号（bible-douay/gutenberg/内置）也翻中文。 */
  var _SRC_CN = { 'bible-douay': '杜埃圣经译本', 'gutenberg': '古腾堡文库',
    'builtin': '内置资料', '内置': '内置资料', 'kanripo': 'Kanripo 公开古籍库',
    'ctext': '中哲文库', 'tls': '通行本', 'sbck': '四部丛刊',
    'w': '四库本', 'j': '通行本', 'chant': '汉达古籍', 'wyg': '文渊阁四库' };
  /* 「kanripo/tls」这类复合代号拆开逐段翻，翻不了的段丢弃（不外露）。 */
  if (!/^https?:\/\//.test(s) && s.indexOf('/') >= 0) {
    var parts = s.split('/').map(function (p) {
      return _SRC_CN[p.trim().toLowerCase()] || '';
    }).filter(Boolean);
    if (parts.length) return parts.join(' · ');
  }
  if (_SRC_CN[s.toLowerCase()]) return _SRC_CN[s.toLowerCase()];
  if (!/^https?:\/\//.test(s)) return s;
  if (/kanripo/i.test(s)) return 'Kanripo 公开古籍库';
  if (/gutenberg/i.test(s)) return '古腾堡文库';
  try { return new URL(s).hostname; } catch (e) { return '线上古籍库'; }
}
/* 节标签有时是卷文件名（KR1a0001_001 / wuxing-dayi.txt），翻成人话。 */
function _secLabel(l) {
  var s = String(l == null ? '' : l).replace(/\.(txt|md|org)$/i, '');
  if (!s) return '';
  if (/^KR\w+?_0*(\d+)$/.test(s)) return '第' + s.replace(/^KR\w+?_0*/, '') + '卷';
  var m = /_0*(\d+)$/.exec(s);
  if (m) return '第' + m[1] + '节';
  /* R3221：纯文件名残留（bible-douay/wuxing-dayi）不上屏——它们只是
   * 内部存储名，读者认不得，归「原文」。 */
  if (!/[\u4e00-\u9fff]/.test(s)) return '原文';
  return s;
}
/* _fmtWhen 用 app.js 的全局版（本文件后加载，同名不重复定义）。 */

/* 剧本单元尾标「ACT IV SCENE XI」→ 第4幕·第11场。 */
function _addr2Cn(a) {
  var s = String(a || '');
  var m = /^ACT\s+(\w+)\s+SCENE\s+(\w+)/i.exec(s);
  if (!m) return s;
  var _ROM = {I:1,II:2,III:3,IV:4,V:5,VI:6,VII:7,VIII:8,IX:9,X:10,
    XI:11,XII:12,XIII:13,XIV:14,XV:15,XVI:16,XVII:17,XVIII:18,XIX:19,XX:20};
  var _r = function (w) { return _ROM[String(w).toUpperCase()] || w; };
  return '第' + _r(m[1]) + '幕·第' + _r(m[2]) + '场';
}


async function doSearch() {
  busy('searchResult', '检索中…');
  const params = new URLSearchParams();
  const q = val('rq');
  if (!q) {
    fail('searchResult', '先写个想查的词，比如「无为」');
    return;
  }
  params.set('q', q);
  if (val('rlayer')) params.set('layer', val('rlayer'));
  if (val('rwork')) params.set('work', val('rwork'));
  try {
    const j = await api('/api/search?' + params.toString());
    const searchCountLine = (j.truncated && j.total > j.count)
      ? '命中 ' + esc(j.count) + ' 条（共 ' + esc(j.total) + ' 条，显示前 ' + esc(j.count) + '）'
      : '命中 ' + esc(j.count) + ' 条';
    paint('searchResult',
      (j.hint ? '<p class="hit-cite">' + esc(j.hint) + '</p>' : '') +
      '<p class="hit-cite">' + searchCountLine + '</p>' +
      renderHits(j.hits, { empty: '无命中，换个词试试？', score: true }));
  } catch (e) {
    failWithRetry('searchResult', '检索失败：' + e.message, function () { doSearch(); });
  }
}

async function doResearch() {
  busy('researchResult', '研究中…');
  const q = val('rq2');
  if (!q) {
    fail('researchResult', '先写个想查的词，比如「无为」');
    return;
  }
  const params = new URLSearchParams({ q: q });
  const maxAddr = num('rmax');
  // 后端值域是 1-6（超出返回 400），前端先钳制，避免把 400 当成"坏了"。
  if (maxAddr != null) {
    params.set('max_addresses', String(Math.min(Math.max(maxAddr, 1), 6)));
    /* R2350e（R101-P2-7）：钳位与 tr_n 同口径——静默吃掉用户填的
     * 99 会让人以为生效了；照塔罗做法给一句轻提示。 */
    if (maxAddr > 6 || maxAddr < 1)
      showToast('每处最多取 6 条，已按范围内处理', 'info');
  }
  try {
    const j = await api('/api/research?' + params.toString());
    let html = '';
    if (j.refused) {
      /* R233g（R44-P0-2）：判据编号不上屏。 */
      html += '<div class="no-evidence">这个问题库里没对上的材料，不作推测——' +
        esc(j.reason || '换个说法再问问看') + '</div>';
    }
    if (j.steps && j.steps.length) {
      html += '<h3>检索链路</h3><ol class="step-list">';
      j.steps.forEach(function (s) {
        html += '<li>' + esc(/* R2349v（R92-P1-3）：链路行话翻人话 */
          ({search:'先按整句找', 'search-fallback':'整句没命中，换子句翻',
            witnesses:'同一位置各版本对照', compare:'并排比对异文',
            'link-hop':'顺着卦序往下翻'})[s.action] || s.action || '') +
          ' 「' + esc(s.query || '') + '」 → 翻到 ' +
          esc(s.found) + ' 处、留下 ' + esc(s.kept) + ' 处' +
          (s.note ? '（' + esc(s.note) + '）' : '') + '</li>';
      });
      html += '</ol>';
    }
    if (j.comparisons && j.comparisons.length) {
      html += '<h3>同一位置，不同书的说法不一样</h3>';
      j.comparisons.forEach(function (cmp) {
        html += '<div class="finding">' + esc(cmp.addr || '') + '：' +
          esc((cmp.findings || []).length) + ' 处差异</div>';
        var _fseen = {};
        (cmp.findings || []).slice(0, 5).forEach(function (f) {
          var line = _cmpFindingLine(f, cmp.citations);
          if (_fseen[line]) return;
          _fseen[line] = 1;
          html += '<div class="finding">' + esc(line) + '</div>';
        });
      });
    }
    // R000a-04：原读 j.addresses（后端从来没这个键）→ 现读 evidence。
    html += '<h3>证据集</h3>' +
      renderHits(j.evidence, { empty: '无命中，换个词试试？' });
    if (j.flagged && j.flagged.length) {
      html += '<h3>质量闸门标记（默认不采信）</h3>' +
        renderHits(j.flagged, { empty: '' });
    }
    paint('researchResult', html);
  } catch (e) {
    failWithRetry('researchResult', '研究失败：' + e.message, function () { doResearch(); });
  }
}


async function doAddr() {
  busy('addrResult', '定位中…');
  const params = new URLSearchParams();
  var _asch0 = val('ascheme') || 'zhouyi';
  params.set('scheme', _asch0);
  /* R2350e（R101-P2-5/P2-6）：①卦号走 num()——「5.9」不再原文外发
   * 吃 422；②按当前编址方式白名单收参——隐藏字段的残值（切到 bcv
   * 后 aguan/ayao 旧值）不再随 query 发出。 */
  var _asend = _ASCHEME_FIELDS[_asch0] || [];
  /* R2507：爻名校验只在 ayao 真参与查询（zhouyi 编址）时跑——
   * 此前 bcv 查 Proverbs 12:1 都被隐藏字段的残值拦下；正则换
   * 共享 _YAO_RE（修掉了位序反写）。 */
  const _ayv = val('ayao');
  if (_asend.indexOf('ayao') >= 0 && _ayv && !_YAO_RE.test(_ayv)) {
    _failField('ayao', 'addrResult', _YAO_HINT);
    return;
  }
  if (_asend.indexOf('aguan') >= 0 && num('aguan') != null)
    params.set('gua', String(num('aguan')));
  if (_asend.indexOf('ayao') >= 0 && _ayv) params.set('yao', _ayv);
  if (_asend.indexOf('aname') >= 0 && val('aname'))
    params.set('addr_name', val('aname'));
  if (_asend.indexOf('aaddr1') >= 0 && val('aaddr1'))
    params.set('addr1', val('aaddr1'));
  if (_asend.indexOf('aaddr2') >= 0 && val('aaddr2'))
    params.set('addr2', val('aaddr2'));
  try {
    const j = await api('/api/addr?' + params.toString());
    /* R2400（R125-P2）：结果头此前直出裸 scheme 名（zhouyi）——
     * 用下拉框同款中文标签。 */
    var _aschOpt = document.querySelector('#ascheme option:checked');
    var _aschLabel = (_aschOpt && _aschOpt.textContent) || j.scheme;
    paint('addrResult',
      '<p class="hit-cite">' + esc(_aschLabel) + ' · 翻到 ' + esc(j.count) + ' 条</p>' +
      renderHits(j.hits, { empty: '无命中，换个定位参数？' }));
  } catch (e) {
    failWithRetry('addrResult', '定位失败：' + e.message, function () { doAddr(); });
  }
}

async function doCompare() {
  busy('compareResult', '比对中…');
  const gua = num('cgua');
  if (gua == null) {
    fail('compareResult', '卦号要填 1–64 之间的数字');
    return;
  }
  /* R2350e（R101-P1-3 附带）：爻位词表校验——「abc」这类非法爻名
   * 此前直发后端，渲染出「说法不一样+无差异」自相矛盾卡。 */
  const _cyv = val('cyao');
  /* R2507（自测实锤）：原正则 (初|二|三|四|五|上)(九|六) 把位序
   * 搞反——默认值「九二」都过不了校验，10/12 合法爻名全被拒、
   * 反倒放行二九/五六伪名。现统一走共享 _YAO_RE/_YAO_HINT。 */
  if (_cyv && !_YAO_RE.test(_cyv)) {
    _failField('cyao', 'compareResult', _YAO_HINT);
    return;
  }
  const params = new URLSearchParams({ gua: String(gua) });
  if (_cyv) params.set('yao', _cyv);
  try {
    const j = await api('/api/compare?' + params.toString());
    /* R2350e（R101-P1-3）：后端 no_witness 三态此前未消费——
     * 「卦28·用九」这类合法但无比对材料的查询渲染成
     * 「几种版本说法不一样+无差异发现」自相矛盾卡。第三态单列。 */
    if (j.no_witness) {
      paint('compareResult',
        '<h3>' + esc(j.addr || '') + '</h3>' +
        '<div class="no-evidence">📖 这一处没找到可比对的版本材料' +
        '——换个卦爻，或不带爻位整卦比对试试。</div>');
      return;
    }
    let html = '<h3>' + esc(j.addr || '') +
      (j.reference ? '　以《' + esc(_cmpBookName(j.reference, j.citations)) + '》为底本' : '') + '　' +
      (j.agree ? '几种版本说法一致' : '几种版本说法不一样') + '</h3>';
    const witnesses = j.witnesses || {};
    const citations = j.citations || {};
    const ids = Object.keys(witnesses);
    if (ids.length) {
      html += '<div class="cmp-grid">';
      ids.forEach(function (wid) {
        html += '<div class="cmp-wit"><h3>' + esc(humanCite(citations[wid] || '') || wid) + '</h3>' +
          '<p>' + esc(witnesses[wid]) + '</p></div>';
      });
      html += '</div>';
    }
    /* R3305（审-P1-3）：质量闸门扣下的见证此前只在 API 层披露、UI 吞掉
     * ——用户不知道「其实还有一本被扣下」。如实披露出来。 */
    if (j.flagged && Object.keys(j.flagged).length) {
      var _fl = j.flagged;   // {work_id: suspect 标记}
      html += '<div class="no-evidence" style="margin-top:10px;">⚠ 另有 ' +
        Object.keys(_fl).length + ' 本见证被质量闸门扣下、未参与比对：' +
        Object.keys(_fl).map(function (wid) {
          var _nm = humanCite((j.citations || {})[wid] || '') || wid;
          return esc(_nm) + '（' + esc(_fl[wid]) + '）';
        }).join('、') + '</div>';
    }
    // 实测字段：findings[].line（已格式化的一行）+ kind/at/base/others/note。
    if (j.findings && j.findings.length) {
      html += '<h3 style="margin-top:16px;">差异明细</h3>';
      var _seen = {};
      j.findings.forEach(function (f, i) {
        var line = _cmpFindingLine(f, j.citations);
        if (_seen[line]) return;
        _seen[line] = 1;
        html += '<div class="finding" style="border-left-color:' + colorAt(i) + ';">' +
          esc(line) + '</div>';
      });
    } else {
      html += '<div class="no-evidence">无差异发现，换个卦爻试试？</div>';
    }
    paint('compareResult', html);
  } catch (e) {
    failWithRetry('compareResult', '比对失败：' + e.message, function () { doCompare(); });
  }
}

/* R3221：书号→书名缓存（书目/概念两条路都喂），章节标题用它替掉
 * 裸 work_id。 */
var _BS_TITLE = {};
function _bsTitle(wid) {
  return _BS_TITLE[wid] || '';
}

/* R50：书目先给类目 mini-IA，再进单书。分组只改呈现，不改 API
 * 顺序内每组的先后；无 genre 的西方经典归一组，未知类目放后面。 */
var _WORK_GROUP_ORDER = ['命理', '易類', '道家', '卜筮', '五行', '三式',
  '擬易', '占候', '堪輿', '相術', '西方经典'];
function _workGroupName(w) {
  return w.genre || '西方经典';
}
function _workGroupSort(names) {
  return names.slice().sort(function (a, b) {
    var ia = _WORK_GROUP_ORDER.indexOf(a), ib = _WORK_GROUP_ORDER.indexOf(b);
    if (ia < 0) ia = 99;
    if (ib < 0) ib = 99;
    if (ia !== ib) return ia - ib;
    return a.localeCompare(b, 'zh-Hans-CN');
  });
}

async function doWorks() {
  busy('worksResult', '加载中…');
  try {
    const j = await api('/api/works');
    const works = j.works || [];
    works.forEach(function (w) { if (w.id) _BS_TITLE[w.id] = w.title || w.id; });
    if (!works.length) {
      fail('worksResult', '书目还没翻出来——点「列出」试试');
      return;
    }
    var groups = {};
    works.forEach(function (w) {
      var g = _workGroupName(w);
      if (!groups[g]) groups[g] = [];
      groups[g].push(w);
    });
    var names = _workGroupSort(Object.keys(groups));
    var openName = groups['命理'] ? '命理' : names[0];
    let html = '<p class="hit-cite">共 ' + esc(j.total) + ' 部 · 按类目收成 ' +
      esc(String(names.length)) + ' 组，点开翻</p><div class="work-groups">';
    names.forEach(function (g, gi) {
      var list = groups[g] || [];
      html += '<details class="work-group"' + (g === openName ? ' open' : '') + '>' +
        '<summary><span class="work-group-name">' + esc(g) + '</span>' +
        '<span class="work-group-count">' + esc(String(list.length)) + ' 部</span></summary>' +
        '<div class="work-grid">';
      list.forEach(function (w, i) {
        const c = colorAt(gi + i);
        // 实测键名是 id / units（不是 work_id / count）。
        // B-008（R201b）：补展示 genre 与编址率 addressed/anchored——
        // 可编址率是本项目核心质量指标。
        const rate = w.units ? Math.round((w.addressed || 0) / w.units * 100) : null;
        const anchoredRate = w.units ? Math.round((w.anchored || 0) / w.units * 100) : null;
        /* R228d：整卡可点但纯 div 时键盘不可达——补 role/tabindex，
         * Enter/Space 触发在 initReading 的全局 keydown 委托里。 */
        html += '<div class="calc-block work-card" role="button" tabindex="0" data-work="' + esc(w.id) +
          '" title="书目编号 ' + esc(w.id) + '" style="border-left:3px solid ' + c + ';">' +
          '<div class="work-row-main"><h3 style="color:' + c + ';">' + esc(w.title || w.id) + '</h3>' +
          '<span class="work-count">' + esc(w.units == null ? '?' : w.units) + ' 段</span></div>' +
          '<p class="work-sub">' +
          (w.genre ? esc(w.genre) + ' · ' : '') +
          esc(_srcLabel(w.source)) + ' · 可定位 ' +
          esc(rate == null ? '?' : rate + '%') +
          (anchoredRate == null ? '' : '（细到节 ' + anchoredRate + '%）') + '</p></div>';
      });
      html += '</div></details>';
    });
    html += '</div>';
    paint('worksResult', html);
  } catch (e) {
    failWithRetry('worksResult', '加载失败：' + e.message, function () { doWorks(); });
  }
}

/** 书目卡片点击 → 打开这本书（读书 tab 的结构页）。
 * R2349v（R92-P2-4）：此前点书卡跳检索页+硬塞默认词「無爲」——
 * 英文书稳定 0 命中，「打开书」的意图落空成「按书过滤的搜索」。 */
function searchByWork(workId) {
  var wf = el('bswork');
  if (wf) wf.value = workId;
  /* R3221：框里回填的是内部代号——挂一行「已选《书名》」让读者认得出。 */
  var hint = el('bswork_hint');
  if (hint) {
    var t = _BS_TITLE[workId];
    hint.hidden = !t;
    hint.textContent = t ? '已选：《' + t + '》' : '';
  }
  activateRsec('rsec-bookstudy');
  activateBssec('bs-structure');
  showToast('翻开了这本书的结构——点章节看正文', 'info');
}

/* R2502：线程视图代际闸——「查看/删除/改状态/建线程/过滤」每条都
 * 重画 threadResult 且各自独立 await，并发出拳时后到覆盖先到（删完
 * 半秒又回弹详情/旧列表）。照 _XZ_GEN/_TH_GEN 先例：每个操作入口
 * 抬代际号，过代际的旧响应不写屏。 */
var _TR_VIEW_GEN = 0;
function _threadListPaint(emptyHtml) {
  var _g = ++_TR_VIEW_GEN;
  return _threadListHtml().then(function (h) {
    if (_g !== _TR_VIEW_GEN) return;   /* 过代际不写屏 */
    paint('threadResult', h || (emptyHtml ||
      '<div class="no-evidence">还没有研究线程——写个主题就能开一条～</div>'));
  });
}

/** 研究线程：原来发 {topic}，后端要 {kind,claim,method} → 必然 422
 *  （R000a-05）。这里按 ThreadRecordRequest 发一条 refusal 型 claim——
 *  refusal 是唯一允许无证据的 kind（G7：「证据不足」本身是合法研究输出），
 *  正好适配"新建一个空线程"这个语义。 */
async function doThread() {
  /* R2513（审-P2）：代际号必须入口抬——此前在响应落地才 ++，
   * 语义反成「先发起后完成的旧操作必胜」。与 showThread 对齐。 */
  var _g = ++_TR_VIEW_GEN;
  busy('threadResult', '创建中…');
  const topic = val('tq') || '新线程';
  /* R2349v（R92-P2-6）：空主题原来静默开一条「新线程」——先内联提示，
   * 用户知道自己在建什么。 */
  if (!val('tq')) {
    var _tq = el('tq');
    if (_tq && !_tq.value.trim()) { fail('threadResult', '先写个主题名，比如「无为在不同本子的差异」'); return; }
  }
  try {
    try { localStorage.setItem('threads_seen_v1', '1'); } catch (eTS) {}
    const j = await postJSON('/api/threads', {
      kind: 'refusal',
      claim: '开题：' + topic + '（尚无证据，待检索后补充）',
      method: 'web-new-thread',
      confidence: 'open',
      topic: topic   /* R228s：后端用 topic 真开 thread 行，claim 绑定其上 */
    });
    let html = '<div class="no-evidence">线程开好了（#' + esc(j.thread_id) + '）</div>' +
      /* R201b（B-005）：展示 claim 内容与证据数——用户能确认「记下了什么」，
       * 不再只回一行 id（响应键 claim/n_evidence 原本零引用）。 */
      '<div class="calc-block" style="margin:10px 0;">' +
      '<p style="font-size:14px;line-height:1.6;">' + esc(j.claim || '') + '</p>' +
      (j.n_evidence != null ? '<p style="font-size:12px;color:var(--secondary);">翻到 ' +
        esc(j.n_evidence) + ' 条材料</p>' : '') + '</div>';
    /* R228l：创建与拉列表分两段 try——第二步失败时不能报「创建失败」，
     * 那会误导用户重试造出重复线程。 */
    try {
      html += await _threadListHtml();
    } catch (e2) {
      html += '<div class="no-evidence">线程已创建，列表刷新失败：' +
        esc(e2.message) + '</div>';
    }
    /* R2502+R2513：过代际不写屏——到得晚的旧创建不盖新视图；
     * catch 同款校验（陈旧失败不盖新成功）。 */
    if (_g !== _TR_VIEW_GEN) return;
    paint('threadResult', html);
  } catch (e) {
    if (_g !== _TR_VIEW_GEN) return;
    failWithRetry('threadResult', '创建失败：' + e.message, function () { doThread(); });
  }
}

async function _threadListHtml() {
  /* R2349z（R96-P1-1a）：收起的/聊完的线程此前从列表永久消失——
   * 后端 resume() 只查 open。加状态过滤 chip，默认仍「进行中」。 */
  const list = await api('/api/threads?status=' +
                         encodeURIComponent(_threadStatus));
  var html = '<div class="thread-filters" style="display:flex;gap:6px;' +
    'margin-bottom:8px;flex-wrap:wrap;">' +
    [['open', '进行中'], ['parked', '先收起'], ['closed', '已结束']]
      .map(function (kv) {
        return '<button type="button" class="chip' +
          (_threadStatus === kv[0] ? ' active' : '') +
          '" data-thread-filter="' + kv[0] + '">' + kv[1] + '</button>';
      }).join('') + '</div>';
  /* R2400（R124-P1-1）：0 条线程时只剩筛选条+整片空白——按状态给
   * 相应的空态句（进行中没有就引导开一个，收起/结束是正常空空）。 */
  if (!(list.threads || []).length) {
    /* R2400（R138-P0-2）：清盘后谎称「还没开过」——本地标记住
     * 「有过线程」；空+见过 = 云端被清，说真话。 */
    var _seenT = false;
    try { _seenT = localStorage.getItem('threads_seen_v1') === '1'; }
    catch (eS) {}
    var _emptyTxt = _seenT
      ? '云端的研究记录被服务重启清掉了——这类笔记只存服务器上，重启就没啦。'
      : {open: '还没有进行中的研究线程——搜个词顺手开一个？',
         parked: '没有先收起的线程。',
         closed: '还没有聊完的线程。'}[_threadStatus];
    /* R3339（审-中）：本机留档题头接上——清盘后至少还看得见
     * 「开过哪些题」（只题头，原文已随云端清盘）。 */
    var _mir = [];
    try { _mir = (_thrMirrorLoad().items || []); } catch (eM) {}
    var _mirHtml = '';
    if (_seenT && _mir.length) {
      _mirHtml = '<div class="thread-meta" style="margin:10px 0 4px;">' +
        '本机留档（题头）：</div>';
      _mir.forEach(function (x) {
        /* R3369（审-低-9）：留档行此前只读——想清一条得连缸端。
         * 加单条移除钮（data-thread-mir-del 走 _thrMirrorDrop）。 */
        _mirHtml += '<div class="thread-item thread-item-mir">' +
          '<div class="thread-topic">' + esc(x.topic || '') + '</div>' +
          '<div class="thread-meta">本机留档 · ' +
          esc({open:'进行中', closed:'已结束', parked:'先收起'}[x.status] ||
             x.status || '') +
          ' · ' + esc(x.updated_at || '') + '</div>' +
          '<div class="thread-actions">' +
          '<button class="thread-del" type="button" data-thread-mir-del="' +
          esc(x.id) + '" aria-label="移除这条留档">移</button></div></div>';
      });
    }
    return html + '<div class="ph-empty" style="margin-top:10px;">' +
      _emptyTxt + '</div>' + _mirHtml;
  }
  try { localStorage.setItem('threads_seen_v1', '1'); } catch (eT) {}
  /* R3339（审-中）：非空列表顺手写镜像——题头级本机留档。 */
  try { _thrMirrorSave(list.threads || []); } catch (eMS) {}
  (list.threads || []).forEach(function (t) {
    /* R232d（R40-A12）：opened_at 一直在回——补上「开题日期」让老线程
     * 一眼可辨新旧（updated_at 只记最近动静）。 */
    var _opened = t.opened_at ? (' · 开题 ' + esc(_fmtWhen(t.opened_at))) : '';
    html += '<div class="thread-item"><div class="thread-topic">' +
      esc(t.topic || '') + '</div>' +
      '<div class="thread-meta">#' + esc(t.id) + ' · ' +
      /* R2349z（R96-P1-1b）：'shelved' 是死键——后端枚举是
       * open/parked/closed，收起的线程此前渲染裸 'parked'。 */
      esc({open:'进行中', closed:'已结束', parked:'先收起'}[t.status] || t.status) +
      ' · 聊了 ' + esc(t.turns) + ' 轮 / 记了 ' + esc(t.claims) + ' 条 · ' +
      esc(t.updated_at || '') + _opened + '</div>' +
      '<div class="thread-actions">' +
      '<button class="thread-view" type="button" data-thread="' + esc(t.id) +
      '">查看</button>' +
      '<button class="thread-del" type="button" data-thread-del="' + esc(t.id) +
      '" aria-label="删除线程 #' + esc(t.id) + '">删</button></div></div>';
  });
  /* R232d（R40-A12）：线程超 50 条被截断——如实披露总数，
   * 不再让用户以为列表就这么多。 */
  if (list.truncated && list.total != null) {
    html += '<div class="thread-meta" style="margin-top:8px;">线程有点多（共 ' +
      esc(list.total) + ' 条），先看最近的 ' + esc(list.limit || 50) +
      ' 条</div>';
  }
  /* R3369（审-P1-3）：孤儿手记此前零出口——删过线程的手记原文
   * 沉库不可见。列表尾收进折叠块，打开可见。 */
  try {
    var _oc = await api('/api/claims?orphaned=true&limit=200');
    var _ocArr = (_oc && _oc.claims) || [];
    if (_ocArr.length) {
      html += '<details class="claim-orphans" style="margin-top:14px;">' +
        '<summary style="cursor:pointer;font-size:13px;color:var(--secondary);">' +
        '散落的研究笔记（' + esc(_ocArr.length) +
        ' 条——删过的线程里留下来的）</summary>';
      _ocArr.forEach(function (c) {
        html += '<div class="claim-box" style="margin-top:6px;">' +
          '<span class="claim-kind">笔记</span>' + esc(c.claim || '') +
          '<span class="claim-conf">' +
          (c.created_at ? esc(_fmtWhen(c.created_at)) : '') +
          '</span></div>';
      });
      html += '</details>';
    }
  } catch (eOc) {}
  return html;
}

async function deleteThread(tid, btn) {
  /* R2400（R124-P2-3）：原生 confirm() 与全局两段式口径不一致——
   * 对齐排盘历史的「再点一次确认」武装模式（3s 窗口）。 */
  if (btn) {
    if (btn.dataset.armed !== '1') {
      btn.dataset.armed = '1';
      var _origTxt = btn.textContent;
      btn.textContent = '再点确认';
      btn.setAttribute('aria-label', '再点一次确认删除这条线程');
      setTimeout(function () {
        btn.dataset.armed = '';
        btn.textContent = _origTxt;
        btn.removeAttribute('aria-label');
      }, 3000);
      return;
    }
    btn.dataset.armed = '';
  }
  /* R2513（审-P2）：DELETE 在途无闸——三四连点会重武装再发第二个
   * DELETE 吃 404 误报「删除失败」。同文件 note/status 的
   * dataset.inflight 先例对齐。 */
  if (btn) {
    if (btn.dataset.inflight === '1') return;
    btn.dataset.inflight = '1';
  }
  var _g = ++_TR_VIEW_GEN;   /* R2502：删除本身也是一次视图操作 */
  try {
    await api('/api/threads/' + encodeURIComponent(tid), { method: 'DELETE' });
    /* R3339（审-中）：镜像墓碑——删过的题头不随下次列表并集复尸。 */
    try { _thrMirrorDrop(tid); } catch (eMD) {}
    showToast(_dayPick(['线程已删除','这条研究记录清掉了','已删除，列表干净了'], 'del'), 'success');
    if (btn) btn.dataset.inflight = '';   /* 成功路径按钮随列表重画摘除，
     * 复位兜底防御。 */
    if (_g !== _TR_VIEW_GEN) return;   /* 删除途中有新操作则不画（但 toast 照给） */
    /* 列表与详情共用 threadResult——重拉列表覆盖回列表态 */
    _threadListPaint('<div class="no-evidence">还没有研究线程——上面写个主题就能开一条</div>')
      .catch(function (e2) { showToast('列表刷新失败：' + e2.message, 'warn'); });
  } catch (e) {
    if (btn) btn.dataset.inflight = '';   /* 失败释放——可重试 */
    showToast('删除失败：' + e.message, 'warn');
  }
}

async function showThread(tid) {
  var _g = ++_TR_VIEW_GEN;
  busy('threadResult', '加载线程 #' + tid + '…');
  try {
    const j = await api('/api/threads/' + encodeURIComponent(tid));
    if (_g !== _TR_VIEW_GEN) return;   /* R2502：过代际不写屏 */
    let html = '<h3>线程 #' + esc(tid) + '</h3>';
    (j.turns || []).forEach(function (t) {
      html += '<div class="' + (t.role === 'user' ? 'turn-user' : 'turn-assistant') +
        '">' + (t.role === 'user' ? '你' : '小满') + '：' + esc(t.text || '') + '</div>';
    });
    /* R233y（R54-P1-13）：kind/confidence/role 枚举翻中文，
     * 不再 JSON 直出。 */
    var _KIND_CN = { thread: '线程', summary: '笔记', note: '笔记',
      answer: '结论', link: '关联', diff: '比对', refusal: '存疑' };
    var _CONF_CN = { high: '把握高', mid: '把握中', low: '把握低',
      open: '进行中' };
    var _ROLE_CN = { supports: '支持', contradicts: '反驳',
      context: '背景' };
    (j.claims || []).forEach(function (c) {
      html += '<div class="claim-box"><span class="claim-kind">' +
        esc(_KIND_CN[c.kind] || c.kind) +
        '</span>' + esc(c.claim || '') +
        '<span class="claim-conf">' +
        esc(_CONF_CN[c.confidence] || c.confidence || '') +
        /* R3221：method（web-new-thread 类内部通道名）不上屏；
         * created_at ISO 串转人话时间。可追溯性靠证据行兜。 */
        (c.created_at ? ' · ' + esc(_fmtWhen(c.created_at)) : '') + '</span>';
      (c.evidence || []).forEach(function (ev) {
        html += '<div class="claim-ev">' +
          esc(_ROLE_CN[ev.role] || ev.role) + ' · ' +
          esc(_bsTitle(ev.work_id) || ev.work_id || '') +
          (ev.page_anchor ? ' @' + esc(String(ev.page_anchor).replace(/^KR\w+?_/, '')) : '') +
          '：' + esc(ev.quote || '') + '</div>';
      });
      html += '</div>';
    });
    /* R2349v（R92-P2-6）：「证据回查：0 条还能对得上」对空线程是噪音。 */
    if (j.verify && (j.verify.ok || j.verify.stale)) {
      html += '<div class="interp-basis">证据回查：' + esc(j.verify.ok) +
        ' 条还能对得上' + (j.verify.stale ? '，' + esc(j.verify.stale) +
        ' 条过期了' : '') + '</div>';
    }
    /* R2349v（R92-P1-2）：线程此前只能开/看/删——后端记 claim /
     * 改状态全套接口空转。详情页补「记一条」表单 + 状态钮。 */
    /* R2349z（R96-P1-1c）：详情页此前无回列表入口——再点 tab 也因
     * threadResult 非空不重画，只能刷新页面。 */
    html += '<div style="margin-bottom:10px;">' +
      '<button type="button" class="thread-view" data-thread-back="1">' +
      '← 回列表</button></div>' +
      '<div class="thread-note" style="margin-top:14px;">' +
      '<label for="threadNote" style="font-size:13px;color:var(--secondary);">' +
      '记一条（这条线程的心得/结论）</label>' +
      '<textarea id="threadNote" class="question-input" rows="2" maxlength="2000" ' +
      'placeholder="比如：比较了几个本子，道德经 X 章的说法不一样…"></textarea>' +
      '<div style="display:flex;gap:8px;margin-top:8px;flex-wrap:wrap;">' +
      '<button type="button" class="thread-view" data-thread-note="' + esc(tid) +
      '">记下来</button>' +
      '<button type="button" class="thread-view" data-thread-status="' + esc(tid) +
      '|open">继续聊</button>' +
      '<button type="button" class="thread-view" data-thread-status="' + esc(tid) +
      '|parked">先收起</button>' +
      '<button type="button" class="thread-view" data-thread-status="' + esc(tid) +
      '|closed">这条聊完了</button>' +
      '<button type="button" class="thread-del" data-thread-del="' + esc(tid) +
      '" aria-label="删除线程 #' + esc(tid) + '">删</button></div></div>';
    if (_g !== _TR_VIEW_GEN) return;   /* R2502：渲染途中被超车则不画 */
    paint('threadResult', html);
  } catch (e) {
    if (_g !== _TR_VIEW_GEN) return;
    failWithRetry('threadResult', '加载失败：' + e.message, function () { showThread(tid); });
  }
}

/* ── 读书：两书对照 / 概念研究（R000a-02：原本完全没有处理器）───── */

async function doCompareWorks() {
  busy('cwResult', '对照中…');
  /* R3221：空框时内部兜一组示例书（老子/莊子），输入框不用预填裸书号。 */
  const params = new URLSearchParams({
    work_a: val('cwa') || 'KR5c0057',
    work_b: val('cwb') || 'KR5c0126',
    q: val('cwq') || '無爲'
  });
  try {
    const j = await api('/api/compare_works?' + params.toString());
    if (j.error) {
      fail('cwResult', j.error);
      return;
    }
    let html = '<h3>概念「' + esc(j.concept || '') + '」两书对照</h3><div class="cmp-grid">';
    (j.works || []).forEach(function (w, i) {
      const c = colorAt(i);
      html += '<div class="cmp-wit" style="border-left:3px solid ' + c + ';">' +
        '<h3 style="color:' + c + ';">《' + esc(w.title || w.work_id) + '》 翻到 ' +
        esc(w.n_hits) + ' 条' + (w.truncated ? '（只展示前几条）' : '') + '</h3>' +
        '<p style="font-size:12px;color:var(--secondary);">' +
        (w.attribution ? '底本：' + esc(w.attribution) + ' · ' : '') +
        '各层命中：' + esc(fmtScalar(w.layers)) + '</p>';
      (w.top || []).forEach(function (t) {
        html += '<div class="ev-item"><div class="ev-meta">' + esc(humanCite(t.citation || '')) +
          (t.layer ? ' · ' + esc(t.layer) : '') + '</div>' +
          '<div class="ev-text">' + esc(t.text || '') + '</div>' +
          (t.disclosure ? '<div class="ev-disc">' + esc(t.disclosure) + '</div>' : '') +
          '</div>';
      });
      html += '</div>';
    });
    html += '</div>';
    const shared = j.shared_addresses || [];
    if (shared.length) {
      html += '<h3 style="margin-top:16px;">两本书在同一位置都讲了这件事</h3>';
      // R228o：shared_addresses 项只有 {addr}（research.compare_works），
      // 两书命中是集合语义本身——旧代码读不存在的 s.works 会渲染出
      // "undefined"（契约探针实测抓获的真漂移）。
      shared.forEach(function (s) {
        html += '<div class="finding">' + esc(s.addr || '') + '</div>';
      });
    } else {
      html += '<div class="no-evidence">两本书没在同一位置对上这个词</div>';
    }
    paint('cwResult', html);
  } catch (e) {
    failWithRetry('cwResult', '对照失败：' + e.message, function () { doCompareWorks(); });
  }
}

async function doConcept() {
  busy('conceptResult', '研究中…');
  const q = val('cq');
  if (!q) {
    fail('conceptResult', '先写个概念，比如「无为」');
    return;
  }
  try {
    const j = await api('/api/concept?' + new URLSearchParams({ q: q }).toString());
    let html = '<h3>「' + esc(j.concept || q) + '」在 ' + esc(j.works_with_hits) +
      ' 部书中有命中' + (j.truncated ? '（扫描上限 ' + esc(j.scan_limit) + '）' : '') +
      '</h3>';
    html += '<div class="table-scroll"><table class="works"><thead><tr><th>书</th><th>命中</th><th>层分布</th>' +
      '</tr></thead><tbody>';
    (j.census || []).forEach(function (row) {
      html += '<tr><td>《' + esc(row.title || row.work_id) + '》' +
        /* R232d：底本归属一直在回——同名书区分版本；
         * R3221：kanripo/tls 这类代号过 humanCite 同口径中文化。 */
        (row.attribution ? '<div style="font-size:11px;color:var(--muted);">' +
          esc(_srcLabel(row.attribution)) + '</div>' : '') + '</td>' +
        '<td class="num">' + esc(row.n_hits) + '</td>' +
        '<td>' + esc(fmtScalar(row.layers)) + '</td></tr>';
    });
    html += '</tbody></table></div>';
    /* R232d（R40-A13）：0 命中时后端专门回了引导语 hint，
     * 此前前端不渲染——空结果只剩一张空表。 */
    if (!(j.census || []).length && j.hint) {
      html += '<p class="hit-cite">' + esc(j.hint) + '</p>';
    }
    var _titleById = {};
    (j.census || []).forEach(function (row) {
      if (row.work_id) _titleById[row.work_id] = row.title || row.work_id;
    });
    const shared = j.shared_addresses || [];
    if (shared.length) {
      html += '<h3 style="margin-top:16px;">同一位置的多种说法</h3>';
      shared.forEach(function (s) {
        var wnames = (s.works || []).map(function (wid) {
          return _titleById[wid] || wid;
        });
        html += '<div class="finding">' + esc(s.addr || '') + '　' +
          esc(wnames.join('、')) + '</div>';
      });
      /* R232d：共享址超 30 条被截断——如实披露总数（shared_total 一直在回）。 */
      if (j.shared_truncated && j.shared_total) {
        html += '<div class="finding" style="color:var(--muted);">共 ' +
          esc(j.shared_total) + ' 处同址，先看前 30</div>';
      }
    }
    const first = (j.census || [])[0];
    if (first && first.top && first.top.length) {
      html += '<h3 style="margin-top:16px;">《' + esc(first.title || first.work_id) +
        '》原文样例</h3>' + renderHits(first.top, { empty: '' });
    }
    paint('conceptResult', html);
  } catch (e) {
    failWithRetry('conceptResult', '研究失败：' + e.message, function () { doConcept(); });
  }
}

/* ── 读书：结构 / 章节 / 摘要（原三个子标签无绑定，R000a-03）────── */

async function doBookStructure() {
  const workId = val('bswork');
  if (!workId) {
    fail('bsStructure', '先挑一本书——「书目」页点一本就自动填好了');
    return;
  }
  busy('bsStructure', '加载结构…');
  try {
    const j = await api('/api/bookstudy/structure?' +
      new URLSearchParams({ work_id: workId }).toString());
    if (j.error) {
      fail('bsStructure', j.error);
      return;
    }
    let html = '<h3>《' + esc(j.title || _bsTitle(j.work_id) || '这本书') + '》 · 编址：' +
      esc(_SCHEME_CN[j.scheme] || '按文件') +
      ' · ' + esc(j.n_sections) + ' 节 / ' + esc(j.n_units) + ' 单元</h3>';
    /* R3221：file/无编址书的节行可点——点了把内部文件名填进「文件名」框
     * 并跳章节页，读者不用照抄 KR…_001.txt（scheme 回 null 也算按文件）。 */
    var _isFile = (j.scheme === 'file' || !j.scheme);
    if (_isFile)
      html += '<p class="hit-cite">点任意一节，直接跳到章节页读它～</p>';
    html += '<div class="table-scroll"><table class="works"><thead><tr><th>节</th><th>单元</th><th>字数</th>' +
      '<th>层</th><th>样例</th></tr></thead><tbody>';
    (j.sections || []).forEach(function (s) {
      /* R3347（审-P1）：data-secfile 要存文件 key 而非展示 label——
       * R3305 把 label 改成「卷首/附录（file）」后，label 当 file 传给
       * chapter 必 404。key=['file', <真文件名>]。 */
      var _secFile = (s.key && s.key[0] === 'file') ? s.key[1] : '';
      html += '<tr' + (_isFile && _secFile
          ? ' class="sec-pick" data-secfile="' + esc(_secFile) +
            '" title="读这一节" tabindex="0" role="button" aria-label="读这一节 ' +
            esc(_secLabel(s.label) || s.label || '') + '"'
          : '') + '><td>' + esc(_secLabel(s.label) || s.label || '') + '</td>' +
        '<td class="num">' + esc(s.n_units) + '</td>' +
        '<td class="num">' + esc(s.chars) + '</td>' +
        '<td>' + esc(fmtScalar(s.layers)) + '</td>' +
        '<td>' + esc((s.sample || '').slice(0, 40)) + '</td></tr>';
    });
    html += '</tbody></table></div>';
    paint('bsStructure', html);
  } catch (e) {
    failWithRetry('bsStructure', '加载失败：' + e.message, function () { doBookStructure(); });
  }
}

async function doBookChapter() {
  const workId = val('bswork');
  const scheme = val('bsscheme');
  if (!workId) {
    fail('bsChapter', '先挑一本书——「书目」页点一本就自动填好了');
    return;
  }
  if (!scheme) {
    fail('bsChapter', '先选一个编址方式；没有编址的书去「结构」页看');
    return;
  }
  busy('bsChapter', '加载章节…');
  /* R3264（R52）：古籍阅读进度记忆——切到新书/新节之前，
   * 先把当前节的滚动位置存下来。 */
  if (window.__lastReadPos && window.__lastReadPos.work != null &&
      window.__lastReadPos.section != null) {
    try {
      localStorage.setItem('read:scroll:' + window.__lastReadPos.work + ':' +
        window.__lastReadPos.section, String(window.scrollY || 0));
    } catch (eS) {}
  }
  const params = new URLSearchParams({ work_id: workId, scheme: scheme });
  // R3221：bcv 章号卷内计必须带 addr_name；file 书要带文件名。
  // 按 scheme 门控——隐藏框的残留值不外发（切过编址方式后旧值还在）。
  if (scheme !== 'file' && val('bsaddr1')) params.set('addr1', val('bsaddr1'));
  if (scheme === 'bcv' && val('bsname')) params.set('addr_name', val('bsname'));
  if (scheme === 'file' && val('bsfile')) params.set('file', val('bsfile'));
  try {
    const j = await api('/api/bookstudy/chapter?' + params.toString());
    if (j.error) {
      /* 后端报错里带参数名（file/addr_name），换成动作指引。 */
      fail('bsChapter', String(j.error)
        .replace(/请给 file 参数.*/, '这类书要按文件挑节——「结构」页里复制文件名填到「文件名」')
        .replace(/请同时给 addr_name.*/, '圣经的章号按卷内算——把卷名（如 Genesis）填到「卷名」'));
      return;
    }
    let html = '<h3>' + esc(_bsTitle(j.work_id) ||
      String(j.work_id || '').replace(/_\w+$/, '') || '这本书') + ' · ' +
      esc(_SCHEME_CN[j.scheme] || j.scheme || '按文件') +
      (j.scheme === 'file'
        ? ' · ' + esc(_secLabel(j.section))
        : ' 第 ' + esc(j.section) + ' 节') +
      ' · ' + esc(j.n_units) + ' 段</h3>';
    (j.units || []).forEach(function (u) {
      html += '<div class="ev-item"><div class="ev-meta">' + esc(humanCite(u.citation || '')) +
        (u.addr2 ? ' · ' + esc(_addr2Cn(u.addr2)) : '') + (u.layer ? ' · ' + esc(u.layer) : '') +
        (u.suspect ? ' ⚠ 存疑' : '') + '</div>' +
        '<div class="ev-text">' + esc(_rmMarks(u.text || '')) + '</div></div>';
    });
    /* R3264（R50）：古籍问一嘴——章节页尾加按钮，自动预填上下文。 */
    html += '<div class="bs-ask-wrap"><button type="button" class="bs-ask" ' +
      'data-work="' + esc(j.work_id) + '" ' +
      'data-section="' + esc(j.section) + '" ' +
      'data-scheme="' + esc(j.scheme) + '">🙋 问小满一句</button></div>';
    paint('bsChapter', html);
    try {
      var _bsCh = document.getElementById('bsChapter');
      if (_bsCh && !_bsCh.dataset.askBound) {
        _bsCh.dataset.askBound = '1';
        _bsCh.addEventListener('click', function (e) {
          var _ab = e.target.closest('.bs-ask');
          if (!_ab) return;
          var _title = (typeof _bsTitle === 'function' ? _bsTitle(_ab.dataset.work) : '')
            || _ab.dataset.work;
          var _sec = _ab.dataset.section;
          var _scheme = _ab.dataset.scheme;
          var _secText = (_scheme === 'file')
            ? (typeof _secLabel === 'function' ? _secLabel(_sec) : _sec)
            : '第 ' + _sec + ' 节';
          var _q = '我在读《' + String(_title || '这本书').replace(/[《》]/g, '') + '》' +
            '的 ' + String(_secText || '') + '，想问问：';
          var _inp = document.getElementById('chatInput');
          if (_inp) { _inp.value = _q; _inp.focus(); }
          if (typeof chatOpen === 'function') chatOpen();
        });
      }
    } catch (eA) {}
    /* R3264（R52）：记住本次章节坐标，并恢复之前存过的滚动位置。 */
    window.__lastReadPos = { work: j.work_id, section: j.section };
    try {
      var _sv = parseInt(localStorage.getItem('read:scroll:' + j.work_id + ':' + j.section) || '0', 10);
      if (_sv > 0) {
        setTimeout(function () { window.scrollTo(0, _sv); }, 0);
      }
    } catch (eR) {}
  } catch (e) {
    failWithRetry('bsChapter', '加载失败：' + e.message, function () { doBookChapter(); });
  }
}

async function doBookSummary() {
  const workId = val('bswork');
  if (!workId) {
    fail('bsSummary', '先挑一本书——「书目」页点一本就自动填好了');
    return;
  }
  busy('bsSummary', '加载摘要…');
  try {
    const j = await api('/api/bookstudy/summary?' +
      new URLSearchParams({ work_id: workId }).toString());
    if (j.error) {
      fail('bsSummary', j.error);
      return;
    }
    let html = '<h3>《' + esc(j.title || _bsTitle(j.work_id) || '这本书') + '》知识卡</h3><div class="calc-grid">';
    /* R233y（R54-P1-19）：知识卡字段名半行话化翻一遍。 */
    [
      ['体裁', j.genre], ['编址方式', _SCHEME_CN[j.scheme] || '按文件'], ['章节数', j.n_sections],
      ['段落数', j.n_units], ['总字数', j.total_chars],
      ['各层命中', (j.layers && typeof j.layers === 'object' &&
        !Array.isArray(j.layers))
        ? Object.keys(j.layers).map(function (lk) {
            var lv = j.layers[lk] || {};
            return lk + '：' + (lv.units || '?') + '节·' +
                   (lv.chars || '?') + '字';
          }).join('，')
        : fmtScalar(j.layers)], ['未编址段落', j.unaddressed_units],
      ['存疑段落', j.suspect_units], ['缺字段落', j.skipped_chars_units],
      ['最长一节', j.largest_section && j.largest_section.label
        ? _secLabel(j.largest_section.label) + '（' + j.largest_section.chars + '字）'
        : fmtScalar(j.largest_section)],
      ['最短一节', j.smallest_section && j.smallest_section.label
        ? _secLabel(j.smallest_section.label) + '（' + j.smallest_section.chars + '字）'
        : fmtScalar(j.smallest_section)]
    ].forEach(function (pair, i) {
      if (pair[1] == null) return;
      html += '<div class="calc-block" style="border-left:3px solid ' + colorAt(i) +
        ';"><h3>' + esc(pair[0]) + '</h3><p>' + esc(fmtScalar(pair[1])) + '</p></div>';
    });
    html += '</div>';
    paint('bsSummary', html);
  } catch (e) {
    failWithRetry('bsSummary', '加载失败：' + e.message, function () { doBookSummary(); });
  }
}
