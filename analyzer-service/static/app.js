const tabButtons = document.querySelectorAll(".tab-button");
const tabPanels = document.querySelectorAll(".tab-panel");

const form = document.querySelector("#analyze-form");
const issueInput = document.querySelector("#issue-no");
const monthsInput = document.querySelector("#months-back");
const analyzeButton = document.querySelector("#analyze-button");
const loading = document.querySelector("#loading");
const summary = document.querySelector("#summary");
const weightsEl = document.querySelector("#weights");
const coverageEl = document.querySelector("#coverage");
const analogsEl = document.querySelector("#analogs");
const positionsEl = document.querySelector("#positions");

const strategyForm = document.querySelector("#strategy-form");
const strategyIssueInput = document.querySelector("#strategy-issue-no");
const strategyLookbackInput = document.querySelector("#strategy-lookback-mode");
const manualPositionInput = document.querySelector("#manual-position");
const strategyButton = document.querySelector("#strategy-button");
const strategyLoading = document.querySelector("#strategy-loading");
const strategySummary = document.querySelector("#strategy-summary");
const strategyPick = document.querySelector("#strategy-pick");
const strategyRanking = document.querySelector("#strategy-ranking");
const autoRun = document.querySelector("#auto-run");
const manualRun = document.querySelector("#manual-run");
const autoRunNote = document.querySelector("#auto-run-note");
const manualRunNote = document.querySelector("#manual-run-note");

const weightLabels = {
  same_day: "同日",
  same_seq: "同序号",
  recent_30d: "近30天",
  overall: "整体",
};

let activeRequest = null;
let strategyRequest = null;
let timer = null;
let strategyTimer = null;

function fmtPct(value) {
  return `${Math.round(value * 100)}%`;
}

function rowNumbers(row) {
  return Array.from({ length: 10 }, (_, index) => row[`ball_${index + 1}`]).join(" ");
}

function valuesHtml(values, actualValue) {
  return values
    .map((value) => `<span class="mini-ball ${value === actualValue ? "hit-ball" : ""}">${value}</span>`)
    .join("");
}

function renderWeights(weights) {
  weightsEl.innerHTML = Object.entries(weights)
    .map(([key, value]) => `<div><span>${weightLabels[key]}</span><strong>${fmtPct(value)}</strong></div>`)
    .join("");
}

function renderCoverage(rows) {
  coverageEl.innerHTML = rows
    .map(
      (row) => `
        <div class="coverage-row">
          <strong>${row.month}</strong>
          <span>${row.records} 条</span>
          <span>${row.days} 天</span>
        </div>
      `,
    )
    .join("");
}

function renderAnalogs(rows, actual) {
  const analogHtml = rows.length
    ? rows
        .map(
          (row) => `
            <div class="analog-row">
              <strong>${row.issue_no}</strong>
              <code>${rowNumbers(row)}</code>
            </div>
          `,
        )
        .join("")
    : `<div class="empty">没有找到前三个月同日同序号记录。</div>`;

  const actualHtml = actual
    ? `<div class="analog-row actual"><strong>${actual.issue_no}</strong><code>${rowNumbers(actual)}</code></div>`
    : `<div class="empty">目标期号暂无实际开奖记录。</div>`;

  analogsEl.innerHTML = analogHtml + actualHtml;
}

function renderPositions(positions) {
  positionsEl.innerHTML = positions
    .map((position) => {
      const topRows = position.top5
        .map(
          (item, index) => `
            <tr class="${item.actual_hit ? "hit" : ""}">
              <td><span class="rank">${index + 1}</span></td>
              <td><span class="value">${item.value}</span></td>
              <td><strong>${item.score}</strong></td>
              <td>${item.counts.same_day}</td>
              <td>${item.counts.same_seq}</td>
              <td>${item.counts.recent_30d}</td>
              <td>${item.counts.overall}</td>
            </tr>
          `,
        )
        .join("");

      return `
        <article class="position-card">
          <header>
            <h3>ball_${position.position}</h3>
            <span>Top5</span>
          </header>
          <table>
            <thead>
              <tr>
                <th>#</th>
                <th>号</th>
                <th>分</th>
                <th>同日</th>
                <th>同序</th>
                <th>近30天</th>
                <th>总</th>
              </tr>
            </thead>
            <tbody>${topRows}</tbody>
          </table>
        </article>
      `;
    })
    .join("");
}

function setBusy(kind, busy, startedAt = null) {
  const isStrategy = kind === "strategy";
  const button = isStrategy ? strategyButton : analyzeButton;
  const loadingEl = isStrategy ? strategyLoading : loading;

  if (busy) {
    loadingEl.hidden = false;
    button.disabled = true;
    button.textContent = isStrategy ? "分析中..." : "分析中...";
    const nextTimer = setInterval(() => {
      const seconds = Math.max(1, Math.round((Date.now() - startedAt) / 1000));
      loadingEl.textContent = `查询中 ${seconds}s`;
    }, 1000);
    if (isStrategy) {
      strategyTimer = nextTimer;
    } else {
      timer = nextTimer;
    }
  } else {
    clearInterval(isStrategy ? strategyTimer : timer);
    if (isStrategy) {
      strategyTimer = null;
    } else {
      timer = null;
    }
    loadingEl.hidden = true;
    loadingEl.textContent = "查询中...";
    button.disabled = false;
    button.textContent = isStrategy ? "分析追号" : "分析";
  }
}

async function analyze() {
  if (activeRequest) activeRequest.abort();
  activeRequest = new AbortController();
  const startedAt = Date.now();
  clearInterval(timer);

  setBusy("single", true, startedAt);
  summary.textContent = "正在连接数据库并计算 Top5...";
  positionsEl.innerHTML = "";
  weightsEl.innerHTML = "";
  coverageEl.innerHTML = "";
  analogsEl.innerHTML = "";

  try {
    const response = await fetch("/api/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        issue_no: issueInput.value.trim(),
        months_back: Number(monthsInput.value),
      }),
      signal: activeRequest.signal,
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "分析失败");

    const seconds = ((Date.now() - startedAt) / 1000).toFixed(1);
    summary.textContent = `${data.issue_no}，参考月份：${data.months.join("、")}，序号：${data.target_seq}，近30天：${data.recent_range.start}~${data.recent_range.end}，耗时 ${seconds}s`;
    renderWeights(data.weights);
    renderCoverage(data.coverage);
    renderAnalogs(data.analogs, data.actual);
    renderPositions(data.positions);
  } catch (error) {
    if (error.name !== "AbortError") {
      summary.textContent = error.message;
      weightsEl.innerHTML = "";
      coverageEl.innerHTML = "";
      analogsEl.innerHTML = "";
      positionsEl.innerHTML = "";
    }
  } finally {
    activeRequest = null;
    setBusy("single", false);
  }
}

function renderStrategyPick(data) {
  const best = data.ranking[0];
  if (!best) {
    strategyPick.innerHTML = `<div class="empty">没有足够历史窗口做回测。</div>`;
    return;
  }
  strategyPick.innerHTML = `
    <div class="pick-number">第 ${data.recommended_position} 名</div>
    <div class="pick-stats">
      <span>6期胜率 <strong>${best.win_rate}%</strong></span>
      <span>回测窗口 <strong>${best.windows}</strong></span>
      <span>平均命中 <strong>${best.avg_hits}</strong></span>
      <span>平均首中 <strong>${best.avg_first_hit_step || "-"}</strong></span>
    </div>
  `;
}

function renderRanking(rows) {
  strategyRanking.innerHTML = rows
    .slice(0, 10)
    .map(
      (row, index) => `
        <div class="ranking-row ${index === 0 ? "best" : ""}">
          <span>${index + 1}</span>
          <strong>第 ${row.position} 名</strong>
          <em>${row.win_rate}%</em>
          <small>${row.wins}/${row.windows} 组</small>
        </div>
      `,
    )
    .join("");
}

function renderRun(container, rows) {
  container.innerHTML = `
    <table>
      <thead>
        <tr>
          <th>期</th>
          <th>期号</th>
          <th>Top5</th>
          <th>开奖号</th>
          <th>结果</th>
          <th>累计</th>
        </tr>
      </thead>
      <tbody>
        ${rows
          .map(
            (row) => `
              <tr class="${row.hit ? "hit" : ""}">
                <td>${row.step}</td>
                <td>${row.issue_no}</td>
                <td><div class="mini-balls">${valuesHtml(row.top5, row.actual_value)}</div></td>
                <td>${row.actual_value || "-"}</td>
                <td><span class="status-pill ${row.status}">${row.status === "hit" ? "中" : row.status === "miss" ? "未中" : "待开"}</span></td>
                <td>${row.cumulative_hits}</td>
              </tr>
            `,
          )
          .join("")}
      </tbody>
    </table>
  `;
}

async function analyzeStrategy() {
  if (strategyRequest) strategyRequest.abort();
  strategyRequest = new AbortController();
  const startedAt = Date.now();
  clearInterval(strategyTimer);

  setBusy("strategy", true, startedAt);
  strategySummary.textContent = "正在回测名次并模拟连续 6 期...";
  strategyPick.innerHTML = "";
  strategyRanking.innerHTML = "";
  autoRun.innerHTML = "";
  manualRun.innerHTML = "";
  autoRunNote.textContent = "";
  manualRunNote.textContent = "";

  try {
    const manualPosition = manualPositionInput.value ? Number(manualPositionInput.value) : null;
    const response = await fetch("/api/strategy", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        issue_no: strategyIssueInput.value.trim(),
        lookback_mode: strategyLookbackInput.value,
        chase_count: 6,
        manual_position: manualPosition,
      }),
      signal: strategyRequest.signal,
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "追号分析失败");

    const seconds = ((Date.now() - startedAt) / 1000).toFixed(1);
    const lookbackRange = data.lookback_range
      ? `${data.lookback_range.start}~${data.lookback_range.end}`
      : data.months.join("、");
    strategySummary.textContent = `${data.base_issue_no}，连续期号：${data.issue_nos.join("、")}，回看范围：${data.lookback_label}（${lookbackRange}），耗时 ${seconds}s`;
    renderStrategyPick(data);
    renderRanking(data.ranking);
    renderRun(autoRun, data.auto_run);
    renderRun(manualRun, data.manual_run);
    autoRunNote.textContent = `自动推荐固定追第 ${data.recommended_position} 名`;
    manualRunNote.textContent = `手动模拟固定追第 ${data.manual_position} 名`;
  } catch (error) {
    if (error.name !== "AbortError") {
      strategySummary.textContent = error.message;
    }
  } finally {
    strategyRequest = null;
    setBusy("strategy", false);
  }
}

tabButtons.forEach((button) => {
  button.addEventListener("click", () => {
    const target = button.dataset.tab;
    tabButtons.forEach((item) => item.classList.toggle("active", item === button));
    tabPanels.forEach((panel) => panel.classList.toggle("active", panel.id === `${target}-tab`));
  });
});

form.addEventListener("submit", (event) => {
  event.preventDefault();
  analyze();
});

strategyForm.addEventListener("submit", (event) => {
  event.preventDefault();
  analyzeStrategy();
});
