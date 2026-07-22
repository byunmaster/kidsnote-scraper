/**
 * GUI(web/index.html) 프런트엔드 로직 테스트.
 *
 * 브라우저도 pywebview 도 없이, <script> 블록만 떼어내 최소한의 DOM 스텁 위에서
 * 실행한다. 파이썬 브리지(window.pywebview.api) 자리에는 가짜 구현을 꽂아
 * 타임아웃·예외·{ok:false} 같은 실패를 마음대로 주입하고, 그때 UI 가
 *
 *   - 사유를 사용자에게 알리는지
 *   - 버튼을 항상 "다시 시도 가능한" 상태로 되돌리는지(소프트락 방지)
 *
 * 를 검사한다. 렌더링(CSS·레이아웃)이나 실제 WebView 동작은 검증 대상이 아니다.
 *
 * 실행:  node tests/gui_harness.js [index.html 경로]
 */
const fs = require("fs");
const path = require("path");

const HTML = process.argv[2] || path.join(
  __dirname, "..", "src", "kidsnote_downloader", "gui", "web", "index.html");
const src = fs.readFileSync(HTML, "utf8").split("<script>")[1].split("</script>")[0];

// ---------------------------------------------------------------- DOM 스텁
const alerts = [];
const docListeners = {};

function el(id){
  return {
    id, textContent: "", value: "", innerHTML: "", disabled: false,
    dataset: {}, style: {}, scrollTop: 0, scrollHeight: 0,
    classList: {
      _s: new Set(),
      add(c){ this._s.add(c); },
      remove(c){ this._s.delete(c); },
      contains(c){ return this._s.has(c); },
      toggle(c, on){
        if (on === undefined) on = !this._s.has(c);
        on ? this._s.add(c) : this._s.delete(c);
      },
    },
    appendChild(){},
    addEventListener(ev, fn){ (this._h ||= {})[ev] = fn; },
    click(){ this._h && this._h.click && this._h.click(); },
    focus(){},
  };
}

const els = {};
global.document = {
  getElementById: id => (els[id] ||= el(id)),
  createElement: () => el("new"),
  querySelectorAll: () => [],
  addEventListener: (ev, fn) => { (docListeners[ev] ||= []).push(fn); },
};

const listeners = {};
global.window = {
  addEventListener: (ev, fn) => { (listeners[ev] ||= []).push(fn); },
  alert: m => alerts.push(m),
  pywebview: null,
};
global.setInterval = () => 0;  // 재시도 타이머는 테스트에서 직접 호출한다

// 스텁은 class 속성을 파싱하지 않으므로, HTML 에서 hidden 으로 시작하는
// 요소만 수동으로 맞춰 준다.
["main-card", "open-btn"].forEach(id =>
  document.getElementById(id).classList.add("hidden"));

// 예상된 실패에서 앱이 남기는 console.error 는 출력하지 않는다.
const realError = console.error;
console.error = () => {};

eval(src);  // 여기서 index.html 의 함수·핸들러가 이 스코프에 정의된다

// ---------------------------------------------------------------- 검사 도구
const w = global.window;
const get = id => document.getElementById(id);
let failures = 0;

function check(name, cond){
  console.log((cond ? "PASS " : "FAIL ") + name);
  if (!cond) failures++;
}

// 성공 응답을 돌려주는 기본 가짜 브리지
function fakeApi(over){
  return { api: Object.assign({
    get_meta: async () => ({
      types: [{ key: "report", label: "알림장", default: true }],
      default_out: "/out",
    }),
    login: async () => ({ ok: true, children: [{ id: 1, name: "아이" }] }),
    start_download: async () => ({ ok: true }),
    cancel_download: async () => ({ ok: true }),
    choose_folder: async () => ({ ok: true, path: "/picked" }),
    open_folder: async () => ({ ok: true }),
  }, over) };
}

const ready = async () => {
  for (const fn of (listeners["pywebviewready"] || [])) await fn();
};

// ---------------------------------------------------------------- 시나리오
(async () => {
  // 1) 브리지가 준비되기 전 클릭 — 안내가 뜨고 버튼은 잠긴 채 유지
  get("username").value = "u"; get("password").value = "p";
  await get("login-btn")._h.click();
  check("브리지 미준비 시 안내", alerts.length === 1 && /준비/.test(alerts[0]));
  check("브리지 미준비 시 버튼 잠김 유지", get("login-btn").textContent === "준비 중...");

  // 2) 초기화 실패 — 알림은 한 번만, 버튼은 잠긴 채, 재시도 가능
  alerts.length = 0;
  w.pywebview = fakeApi({ get_meta: async () => { throw new Error("meta fail"); } });
  await ready();
  check("초기화 실패 시 알림", alerts.length === 1);
  check("초기화 실패 시 버튼 잠김 유지", get("login-btn").textContent === "준비 중...");
  await init();  // 감시 타이머가 하는 재시도
  check("초기화 재시도 중 알림 반복 없음", alerts.length === 1);

  // 3) 초기화 성공 — 로그인 버튼 활성화
  w.pywebview = fakeApi({ login: async () => { throw new Error("bridge blew up"); } });
  await ready();
  check("초기화 후 로그인 버튼 활성화",
    get("login-btn").disabled === false && get("login-btn").textContent === "로그인");

  // 4) 로그인 중 브리지 예외 — 알림 + 버튼 복구(재시도 가능)
  alerts.length = 0;
  await get("login-btn")._h.click();
  check("로그인 예외 시 알림", alerts.length === 1 && /앱에서 문제가 발생/.test(alerts[0]));
  check("로그인 예외 후 버튼 복구",
    get("login-btn").disabled === false && get("login-btn").textContent === "로그인");

  // 5) 로그인 성공 — 조용히 메인 화면으로
  w.pywebview = fakeApi({
    start_download: async () => ({ ok: false, error: "이미 다운로드가 진행 중입니다." }),
  });
  alerts.length = 0;
  await get("login-btn")._h.click();
  check("로그인 성공 시 알림 없음", alerts.length === 0);
  check("로그인 성공 시 메인 화면 전환", get("login-card").classList.contains("hidden"));

  // 이후 시나리오를 위해 체크박스가 선택된 것처럼 보이게 한다
  document.querySelectorAll = sel => [{ checked: true, value: /type/.test(sel) ? "report" : "1" }];

  // 6) 다운로드 시작 실패 — 실행 중 UI 를 해제해 다시 시작할 수 있어야 한다
  alerts.length = 0;
  await get("download-btn")._h.click();
  check("시작 실패 시 알림", alerts.length === 1 && /이미 다운로드/.test(alerts[0]));
  check("시작 실패 후 버튼 복구",
    get("download-btn").disabled === false &&
    get("download-btn").textContent === "다운로드 시작");

  // 7) 중단 요청 실패 — 중단 버튼을 다시 누를 수 있어야 한다
  w.pywebview.api.start_download = async () => ({ ok: true });
  await get("download-btn")._h.click();
  check("실행 중 버튼은 '중단'", get("download-btn").textContent === "중단");
  w.pywebview.api.cancel_download = async () => { throw new Error("cancel fail"); };
  alerts.length = 0;
  await get("download-btn")._h.click();
  check("중단 실패 시 알림", alerts.length === 1 && /앱에서 문제가 발생/.test(alerts[0]));
  check("중단 실패 후 다시 누를 수 있음",
    get("download-btn").disabled === false && get("download-btn").textContent === "중단");

  // 8) 완료 이벤트가 유실돼도 ended 신호로 실행 중 상태가 풀린다
  w.onProgress({ phase: "ended" });
  check("ended 로 실행 상태 해제", get("download-btn").textContent === "다운로드 시작");

  // 9) 일부만 실패한 완료 — '완료!' 로 보이지 않고 사유를 알린다
  alerts.length = 0;
  w.onProgress({ phase: "all_done", downloaded: 3, skipped: 0, failed: 0, errors: 2 });
  check("부분 실패는 완료로 표시 안 함", /일부 실패/.test(get("status").textContent));
  check("부분 실패 알림", alerts.length === 1 && /일부 내용을 받지 못했습니다/.test(alerts[0]));

  // 10) 깨진 진행 이벤트가 와도 죽지 않는다
  w.onProgress(undefined);
  w.onProgress({ phase: "download", total: 0 });
  w.onProgress({ phase: "알 수 없는 단계" });
  check("깨진 진행 이벤트 무해", true);

  // 11) 폴더 열기 실패 — 사유를 알린다
  w.pywebview.api.open_folder = async () => ({ ok: false, error: "저장 폴더를 찾을 수 없습니다." });
  alerts.length = 0;
  await get("open-btn")._h.click();
  check("폴더 열기 실패 알림", alerts.length === 1 && /저장 폴더를 찾을 수 없습니다/.test(alerts[0]));

  console.error = realError;
  console.log(failures ? `\n${failures}건 실패` : `\n전부 통과`);
  process.exit(failures ? 1 : 0);
})();
