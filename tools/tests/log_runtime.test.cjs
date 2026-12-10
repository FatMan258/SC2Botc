// 直接执行正式的 Galaxy 日志函数体（只去掉类型标注），用 JS 模拟运行。
// 原生 UI 调用全部打桩：这里校验的是逻辑与边界，不是 SC2 的帧率或 VM 行为。
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const {test} = require('node:test');
const source = fs.readFileSync(path.join(__dirname, '../../scripts/BOTC.galaxy'), 'utf8');
// 先把字符串与注释抹成空格（长度不变），再按花括号配对截取函数体。
const clean = source.replace(/"(?:\\.|[^"\\])*"|\/\/[^\r\n]*|\/\*[\s\S]*?\*\//g,
    s => s.replace(/[^\r\n]/g, ' '));
function extract(name) {
    const re = new RegExp('^(?:void|bool|int)\\s+' + name + '\\s*\\([^;{}]*\\)\\s*\\{', 'm');
    const m = re.exec(clean);
    assert(m, name);
    let end = m.index + m[0].length, depth = 1;
    while (depth) {
        if (clean[end] === '{') depth++;
        if (clean[end] === '}') depth--;
        assert(end < clean.length);
        end++;
    }
    return source.slice(m.index, end);
}
function translate(name) {
    return extract(name)
        .replace(/^(?:void|bool|int)\s+(\w+)\s*\(([^)]*)\)/,
            (_, fn, params) => `function ${fn}(${params.replace(/\b(?:int|bool|string)\s+/g, '')})`)
        .replace(/\b(?:int|bool|string)\s+(\w+)\s*;/g, 'let $1;');
}
function array(n, value, name) {
    return new Proxy(Array(n).fill(value), {
        get(a, key) {
            if (/^-?\d+$/.test(String(key))) assert(+key >= 0 && +key < n, `${name}[${key}]`);
            return a[key];
        },
        set(a, key, v) {
            if (/^-?\d+$/.test(String(key))) assert(+key >= 0 && +key < n, `${name}[${key}]`);
            a[key] = v;
            return true;
        }
    });
}
const functions = ['BOTC_LogRender', 'BOTC_LogRenderNow', 'BOTC_LogTaskStart',
    'BOTC_LogStreamStep', 'BOTC_LogTaskStep', 'BOTC_LogTick_Func', 'BOTC_LogOpen',
    'BOTC_LogClose', 'BOTC_LogSetMode', 'BOTC_RingSlot', 'BOTC_PubLogStoreEx',
    'BOTC_PubLogStore', 'BOTC_PubVoteLine', 'BOTC_VoteLogAdd', 'BOTC_PmStoreRaw',
    'BOTC_SayToggle', 'BOTC_HotSwitch', 'BOTC_PmDropPrefix', 'BOTC_ClearAllLogs'];
function runtime() {
    const c = {rows: Array.from({length: 14}, () => []), events: [], pmDraws: 0};
    for (const m of source.matchAll(/^(int|bool|string|fixed)\s*(?:\[(\d+)\])?\s+(g_\w+)\s*;/gm)) {
        const value = m[1] === 'bool' ? false : m[1] === 'string' ? '' : 0;
        c[m[3]] = m[2] ? array(+m[2], value, m[3]) : value;
    }
    for (const m of source.matchAll(/^const\s+int\s+(c_pubLogCap|c_pmLogCap)\s*=\s*(\d+)\s*;/gm)) {
        c[m[1]] = +m[2];
    }
    Object.assign(c, {
        StringLength: s => s.length,
        StringSub: (s, a, b) => s.slice(a - 1, b),
        BOTC_IsPeriodMark: s => s.includes('----'),
        BOTC_SysNormalize: (route, s) => s,
        BOTC_ChatShowAll: s => c.events.push(['chat-all', s]),
        BOTC_PosOf: p => c.g_who.indexOf(p),
        BOTC_PmWithMe: () => 0,
        BOTC_PubHideByBlock: () => false,
        BOTC_PmBoxRender: () => c.pmDraws++,
        BOTC_ChatRender: () => {},
        BOTC_GrimQueueStep: () => {},
        BOTC_LogAddLine: (p, s) => c.rows[p].push(s),
        BOTC_LogViewBtnRender: () => {},
        BOTC_LogFloatPos: () => {},
        PlayerGroupSingle: p => p,
        DialogControlRemoveAllItems: (control, p) => { c.rows[p] = []; c.events.push(['clear', p]); },
        DialogControlSetVisible: () => {},
        DialogSetVisible: (dialog, p, on) => c.events.push(['visible', p, on]),
        BOTC_PmOff: () => false,
        BOTC_SayRender: p => c.events.push(['say', p]),
        BOTC_NoticeSub: (p, s) => c.events.push(['notice', p, s]),
    });
    for (let p = 0; p <= 13; p++) c.g_who[p] = p;
    c.g_teller = 1;
    c.g_logLiveUpdate = true;
    vm.createContext(c);
    vm.runInContext(functions.map(translate).join('\n'), c);
    return c;
}
function start(c, p, mode) {
    c.g_logOpen[p] = true;
    c.g_logMode[p] = mode;
    c.BOTC_LogTaskStart(p);
}
function step(c, p, n = 80) { c.g_logBatch = n; c.BOTC_LogTaskStep(p); }
function drain(c, p) {
    let limit = 20000;
    while (c.g_logTaskN[p] > 0 && limit-- > 0) step(c, p);
    assert(limit > 0, 'loader must finish');
}
function pub(c, s, who = 0) { c.g_chatWhoNow = who; c.BOTC_PubLogStore(s); }
function pm(c, p, s, who = 0) { c.g_chatWhoNow = who; c.BOTC_PmStoreRaw(p, s); }

test('opening a full history only queues a refresh, then streams 320 per tick', () => {
    const c = runtime();
    for (let i = 0; i < 3600; i++) pub(c, `pub-${i}`);
    c.BOTC_LogOpen(13);
    assert.equal(c.g_logOpen[13], true);
    assert.equal(c.g_logRefresh[13], true);
    assert.deepEqual(c.events.filter(e => e[0] === 'visible'), [['visible', 13, true]]);
    assert.equal(c.rows[13].length, 0);
    c.BOTC_LogTick_Func(false, true);
    assert.deepEqual(c.rows[13], []);          // 这一拍只清空列表并对齐游标
    c.BOTC_LogTick_Func(false, true);
    assert.equal(c.rows[13].length, 320);      // 单人吃满预算
    assert.deepEqual(c.rows[13], Array.from({length: 320}, (_, i) => `pub-${i}`));
});

test('public rollover does not replay already read records or misread moved slots', () => {
    const c = runtime();
    c.c_pubLogCap = 4;
    for (let i = 0; i < 4; i++) pub(c, `p${i}`);
    start(c, 2, 0); step(c, 2, 2);
    pub(c, 'p4'); pub(c, 'p5'); drain(c, 2);
    assert.equal(c.g_pubLogBase, 2);
    assert.deepEqual(c.rows[2], Array.from({length: 6}, (_, i) => `p${i}`));
});

test('slow readers skip only history already evicted by the storage policy', () => {
    const c = runtime();
    c.c_pubLogCap = 4;
    for (let i = 0; i < 4; i++) pub(c, `p${i}`);
    start(c, 2, 0); step(c, 2, 1);
    pub(c, 'p4'); pub(c, 'p5'); pub(c, 'p6'); drain(c, 2);
    assert.equal(c.g_pubSkip, 3);
    assert.deepEqual(c.rows[2], ['p0', 'p3', 'p4', 'p5', 'p6']);
});

test('private rollovers retain cursor identity', () => {
    const c = runtime();
    for (let i = 0; i < 900; i++) pm(c, 13, `r${i}`);
    start(c, 13, 1); step(c, 13, 400); pm(c, 13, 'r900'); drain(c, 13);
    assert.deepEqual(c.rows[13], Array.from({length: 901}, (_, i) => `r${i}`));
});

test('vote filter shows only vote records and period marks from the public ring', () => {
    const c = runtime();
    pub(c, 'chat-before', 3);
    c.BOTC_VoteLogAdd('vote-0');
    pub(c, '---- Day 1 ----');
    c.BOTC_PubVoteLine('secret-summary', 2);
    c.BOTC_VoteLogAdd('vote-1');
    pub(c, 'chat-after', 4);
    start(c, 13, 2); drain(c, 13);
    assert.deepEqual(c.rows[13], ['vote-0', '---- Day 1 ----', 'secret-summary', 'vote-1']);
});

test('vote rollover keeps cursor identity and counts only visible evicted rows', () => {
    const c = runtime();
    c.c_pubLogCap = 4;
    c.BOTC_VoteLogAdd('v0'); pub(c, 'c0'); pub(c, '---- Night 1 ----'); c.BOTC_VoteLogAdd('v1');
    start(c, 13, 2); step(c, 13, 1);
    pub(c, 'c1'); pub(c, 'c2'); c.BOTC_VoteLogAdd('v2'); drain(c, 13);
    assert.equal(c.g_pubLogBase, 3);
    assert.equal(c.g_pubVoteSkip, 2);
    assert.deepEqual(c.rows[13], ['v0', 'v1', 'v2']);
});

test('vote page wakes only for visible new entries and reads them once', () => {
    const c = runtime();
    c.BOTC_VoteLogAdd('old'); start(c, 13, 2); drain(c, 13);
    pub(c, 'chat-new');
    assert.equal(c.g_logTaskN[13], 0);
    c.BOTC_VoteLogAdd('new');
    assert.equal(c.g_logTaskN[13], 1);
    drain(c, 13); drain(c, 13);
    assert.deepEqual(c.rows[13], ['old', 'new']);
    pub(c, '---- Day 2 ----');
    assert.equal(c.g_logTaskN[13], 1);
    drain(c, 13);
    assert.deepEqual(c.rows[13], ['old', 'new', '---- Day 2 ----']);
});

test('system page catches public and private entries but hides full vote details', () => {
    const c = runtime();
    pub(c, 'public-old'); c.BOTC_VoteLogAdd('vote-old'); pm(c, 7, 'private-old');
    start(c, 7, 3); step(c, 7, 1);
    pub(c, 'public-new'); c.BOTC_VoteLogAdd('vote-new'); pm(c, 7, 'private-new');
    drain(c, 7);
    assert.deepEqual(c.rows[7], ['public-old', 'public-new', 'private-old', 'private-new']);
    pub(c, 'public-live'); c.BOTC_VoteLogAdd('vote-live'); pm(c, 7, 'private-live'); drain(c, 7);
    assert.deepEqual(c.rows[7].slice(-2), ['public-live', 'private-live']);
});

test('private page shows every room and ignores the view-player filter', () => {
    const c = runtime();
    pm(c, 1, 'from-a', 3); pm(c, 1, 'from-b', 4); pm(c, 1, '---- Day ----', 0);
    c.g_logViewWho[1] = 3; start(c, 1, 1); drain(c, 1);
    assert.deepEqual(c.rows[1], ['from-a', 'from-b', '---- Day ----']);
});

test('box-only hints stay out of the log but period marks stay in', () => {
    const c = runtime();
    pm(c, 1, 'visible', 3);
    c.g_pmBoxOnlyNow = true; pm(c, 1, 'hidden-hint', 3); c.g_pmBoxOnlyNow = false;
    pm(c, 1, '---- Day ----', 0);
    start(c, 1, 1); drain(c, 1);
    assert.deepEqual(c.rows[1], ['visible', '---- Day ----']);
});

test('blocked public lines stay hidden; period markers remain', () => {
    const c = runtime(); pub(c, 'hidden', 3); pub(c, '---- Day ----', 0); pub(c, 'visible', 4);
    c.BOTC_PubHideByBlock = (p, who) => who === 3;
    start(c, 2, 0); drain(c, 2); assert.deepEqual(c.rows[2], ['---- Day ----', 'visible']);
});

test('closing cancels queued work and reopening rebuilds cleanly', () => {
    const c = runtime(); pub(c, 'one'); c.BOTC_LogOpen(2); c.BOTC_LogClose(2);
    for (let i = 0; i < 4; i++) c.BOTC_LogTick_Func(false, true);
    assert.equal(c.rows[2].length, 0);
    c.BOTC_LogOpen(2);
    for (let i = 0; i < 3; i++) c.BOTC_LogTick_Func(false, true);
    assert.deepEqual(c.rows[2], ['one']);
});

test('changing tabs cancels the old task', () => {
    const c = runtime(); pub(c, 'public'); pm(c, 2, 'private'); start(c, 2, 0);
    c.BOTC_LogSetMode(2, 1);
    for (let i = 0; i < 3; i++) c.BOTC_LogTick_Func(false, true);
    assert.deepEqual(c.rows[2], ['private']);
});

test('mouse and Tab share cooldown and write no log entries', () => {
    const c = runtime();
    c.BOTC_SayToggle(2); const first = c.g_chatSay[2];
    for (let i = 0; i < 1000; i++) c.BOTC_HotSwitch(2);
    assert.equal(c.g_chatSay[2], first);
    assert.equal(c.events.filter(e => e[0] === 'say').length, 1);
    for (let i = 0; i < 4; i++) c.BOTC_LogTick_Func(false, true);
    c.BOTC_HotSwitch(2); assert.notEqual(c.g_chatSay[2], first);
    assert.equal(c.g_pmLogCount[2], 0); assert.equal(c.g_pubLogCount, 0);
});

test('condition-only timer evaluation cannot mutate state', () => {
    const c = runtime(); pub(c, 'line'); start(c, 2, 0);
    assert.equal(c.BOTC_LogTick_Func(true, false), true);
    assert.equal(c.g_logReadMain[2], 0);
    assert.equal(c.g_sayCool[2], 0);
    assert.deepEqual(c.rows[2], []);
});

test('replay log reads teller private history and stops at its tail', () => {
    const c = runtime();
    pm(c, 1, 'replay-0'); pm(c, 1, 'replay-1'); pm(c, 2, 'other-private');
    start(c, 2, 5);
    step(c, 2, 8);
    assert.deepEqual(c.rows[2], ['replay-0', 'replay-1']);
    assert.equal(c.g_logBatch, 6);
    assert.equal(c.g_logReadPm[2], 2);
    assert.equal(c.g_logTaskN[2], 0);
    c.BOTC_LogTick_Func(false, true);
    assert.deepEqual(c.rows[2], ['replay-0', 'replay-1']);
});

test('one failed draw does not pin scheduling to that player or record', () => {
    const c = runtime(); pub(c, 'line0'); pub(c, 'line1');
    start(c, 1, 0); start(c, 13, 0);
    const draw = c.BOTC_LogAddLine;
    c.BOTC_LogAddLine = (p, s, who) => {
        if (p === 1 && s === 'line0') throw Error('native failure');
        draw(p, s, who);
    };
    assert.throws(() => c.BOTC_LogTick_Func(false, true), /native failure/);
    assert.equal(c.g_logTickNext, 2); assert.equal(c.g_logReadMain[1], 1);
    for (let i = 0; i < 3; i++) c.BOTC_LogTick_Func(false, true);
    assert.deepEqual(c.rows[13], ['line0', 'line1']);
    assert.deepEqual(c.rows[1], ['line1']);
});

test('13 simultaneous readers all get service; each tick draws at most 320', () => {
    const c = runtime();
    for (let i = 0; i < 3600; i++) pub(c, `p${i}`);
    for (let p = 1; p <= 13; p++) start(c, p, 0);
    for (let tick = 0; tick < 6; tick++) {
        const before = c.rows.reduce((n, r) => n + r.length, 0);
        c.BOTC_LogTick_Func(false, true);
        const after = c.rows.reduce((n, r) => n + r.length, 0);
        assert(after - before <= 320);
    }
    for (let p = 1; p <= 13; p++) assert(c.rows[p].length >= 80, `player ${p} must progress`);
    let ticks = 0;
    while (c.g_logTaskN.some(n => n > 0) && ticks++ < 2000) c.BOTC_LogTick_Func(false, true);
    assert(ticks < 2000);
    for (let p = 1; p <= 13; p++) assert.equal(c.rows[p].length, 3600);
});

test('new game clears ring origins, cursors and cooldowns', () => {
    const c = runtime();
    for (let i = 0; i < 3600; i++) pub(c, `p${i}`);
    pm(c, 5, 'hello');
    start(c, 5, 0); step(c, 5, 100);
    c.g_sayCool[5] = 3;
    c.g_pubVoteSkip = 7;
    c.g_pubVoteKind[3] = 1;
    c.BOTC_ClearAllLogs();
    assert.equal(c.g_pubLogBase, 0);
    assert.equal(c.g_pmLogBase[5], 0);
    assert.equal(c.g_pubVoteSkip, 0);
    assert.equal(c.g_pubVoteKind[3], 0);
    assert.equal(c.g_logReadMain[5], 0);
    assert.equal(c.g_logTaskN[5], 0);
    assert.equal(c.g_sayCool[5], 0);
    assert.equal(c.g_logRefresh[5], true);
    pub(c, 'new');
    c.BOTC_LogTick_Func(false, true);
    c.BOTC_LogTick_Func(false, true);
    assert.deepEqual(c.rows[5], ['new']);
});
