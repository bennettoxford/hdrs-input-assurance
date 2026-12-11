/* Runs after the report's own script inside a generated synthetic report. */
(() => {
  const element = (id) => document.getElementById(id);
  const chart = element("explorer-bars");
  const rows = () => [...chart.querySelectorAll(".bar-row")];
  const labels = () => rows().map((row) => row.querySelector("button").textContent);
  const options = (id) => [...element(id).options].map((option) => option.value);
  const click = (id) => element(id).click();
  const set = (id, value, event = "change") => {
    element(id).value = value;
    element(id).dispatchEvent(new Event(event, { bubbles: true }));
  };
  const key = (target, value) => {
    target.dispatchEvent(new KeyboardEvent("keydown", { key: value, bubbles: true }));
  };
  const average = (slot, value) =>
    element(slot).querySelector(`[data-average="${value}"]`).click();
  const check = (result, message) => {
    if (!result) throw new Error(message);
  };
  const equal = (actual, expected, message) =>
    check(actual === expected, `${message}: expected ${expected}, got ${actual}`);
  const number = (value, digits = 0) => value.toLocaleString(undefined, {
    minimumFractionDigits: digits, maximumFractionDigits: digits,
  });
  const panel = (id) => check(!element(id).hidden, `Expected ${id} to be visible`);
  const checkChart = (mode, context) => {
    check(rows().length > 0, `No chart rows for ${context}`);
    for (const row of rows()) {
      if (mode === "bar") {
        const width = parseFloat(row.querySelector(".fill").style.width);
        check(width >= 0 && width <= 100, `Invalid bar width for ${context}`);
      } else {
        const plot = row.querySelector(".distribution");
        check(plot?.getAttribute("aria-label"), `Missing plot label for ${context}`);
        for (const shape of plot.querySelectorAll("line, rect")) {
          for (const attribute of shape.attributes) {
            check(!/NaN|Infinity/.test(attribute.value), `Invalid plot geometry for ${context}`);
          }
        }
      }
    }
  };

  const scenarios = {
    activity() {
      panel("analysis-panel");
      equal(element("summary-requests").textContent, number(6), "Request count");
      equal(element("summary-files").textContent, number(36), "File count");
      check(!element("open-analysis-table"), "The retired table button appeared");
      click("open-activity-settings");
      check(element("activity-settings-dialog").open, "Activity settings did not open");
      for (const gap of ["5", "10", "15"]) {
        document.querySelector(`input[name="session-gap"][value="${gap}"]`).click();
        equal(element("selection-gap").textContent, `${gap}-minute gap`, "Gap summary");
        for (const nearby of [false, true]) {
          if (element("mode").checked !== nearby) click("mode");
          for (const minimum of [false, true]) {
            if (element("minimum").checked !== minimum) click("minimum");
            equal(element("selection-mode").textContent,
              nearby ? "Include nearby activity" : "Request events only", "Nearby summary");
            equal(element("selection-minimum").textContent,
              minimum ? "5-minute minimum" : "Actual session duration", "Minimum summary");
            checkChart("plot", `activity settings ${gap}/${nearby}/${minimum}`);
          }
        }
      }
      for (const id of ["gap-visual", "mode-visual", "minimum-visual"]) {
        check(element(id).querySelector("svg"), `No activity illustration in ${id}`);
      }
      element("activity-settings-dialog").querySelector("form button").click();
      check(!element("activity-settings-dialog").open, "Activity settings did not close");
      set("rank", "total");
      click("role-researcher");
      check(rows()[0].querySelector(".value").textContent.includes(`${number(15)} minutes`),
        "Nearby activity variant did not select the right values");
      document.querySelector('input[name="session-gap"][value="5"]').click();
      click("mode");
      click("minimum");
      check(rows()[0].querySelector(".value").textContent.includes(`${number(47)} minutes`),
        "Request-only activity variant did not select the right values");
    },

    requests() {
      document.querySelector('input[name="session-gap"][value="5"]').click();
      if (element("mode").checked) click("mode");
      if (element("minimum").checked) click("minimum");
      for (const dimension of options("dimension")) {
        set("dimension", dimension);
        const testedAverage = element("average").value;
        for (const rank of options("rank")) {
          set("rank", rank);
          if (rank === "total") {
            checkChart("bar", dimension);
          } else {
            checkChart("plot", `${dimension}/${rank}/${testedAverage}`);
          }
        }
        average("average-slot", testedAverage === "mean" ? "median" : "mean");
        checkChart("plot", `${dimension}/alternative average`);
      }
      set("dimension", "Method");
      set("rank", "total");
      equal(labels()[0], "null", "Checker rank order");
      check(rows()[0].querySelector(".value").textContent.includes(`${number(4, 1)} minutes`),
        "Checker total");
      check(element("role-checker").disabled, "Last role should remain selected");
      click("role-researcher");
      click("role-unclassified");
      equal(rows()[0].querySelectorAll(".role-lane").length, 3, "Selected role lanes");
      equal(labels()[0], "generate-dataset>R", "Combined role rank order");
      check(rows()[0].querySelector(".value").textContent.includes(`${number(47)} minutes`),
        "Researcher total");
      click("role-researcher");
      click("role-unclassified");
      set("share", "100");
      check(labels().includes("mixed"), "Strict method grouping omitted mixed requests");
      set("share", "80");
      check(!labels().includes("mixed"), "80% method threshold failed");
      set("dimension", "Output-producing tool");
      set("producer-share", "100");
      check(labels().includes("Multiple tools"), "Strict producer grouping failed");
      set("producer-share", "80");
      check(!labels().includes("Multiple tools"), "80% producer threshold failed");
      set("dimension", "Project");
      set("group-search", "CAFÉ", "input");
      equal(labels().join(","), "Café", "Case-insensitive project search");
      set("group-search", "no such project", "input");
      equal(rows().length, 0, "Request search empty state");
      click("reset");
      equal(labels().length, 2, "Request search reset");
    },

    scatter() {
      set("dimension", "Project");
      rows().find((row) => row.querySelector("button").textContent === "Café")
        .querySelector("button").click();
      panel("request-panel");
      equal(element("detail-group").value, "Café", "Selected request group");
      equal(element("request-rows").rows.length, 5, "Filtered request rows");
      set("detail-group", "");
      equal(element("request-rows").rows.length, 6, "Unfiltered request rows");
      for (const x of options("xaxis")) {
        set("xaxis", x);
        for (const y of options("yaxis")) {
          set("yaxis", y);
          const expected = [x, y].includes("delay") ? 4 : 6;
          equal(element("scatter").querySelectorAll("circle[role=button]").length, expected,
            `Scatter points for ${x}/${y}`);
        }
      }
      set("xaxis", "inventory");
      set("yaxis", "checker");
      const svg = element("scatter").querySelector("svg");
      const before = svg.dataset.view;
      const point = new DOMPoint(500, 140).matrixTransform(svg.getScreenCTM());
      svg.dispatchEvent(new WheelEvent("wheel", { clientX: point.x, clientY: point.y, deltaY: -120 }));
      check(svg.dataset.view !== before, "Scatter wheel did not zoom");
      click("plot-reset");
      equal(svg.dataset.view, before, "Scatter reset");

      key(svg.querySelector('circle[aria-label="Request dominant"]'), "Enter");
      panel("file-panel");
      equal(element("file-rows").rows.length, 5, "Scatter drill-down file count");
      click("clear-selection");
      check(element("file-panel").hidden, "Selected request was not cleared");
      click("tab-requests");
      panel("requests-panel");
      key(element("request-rows").querySelector('[data-request-id="dominant"]'), " ");
      equal(element("file-rows").rows.length, 5, "Keyboard request drill-down");
    },

    files() {
      key(element("mode-requests"), "ArrowRight");
      equal(element("mode-files").getAttribute("aria-selected"), "true", "Keyboard mode selection");
      check(element("tab-plots").hidden, "Request plots visible in file mode");
      for (const dimension of options("file-dimension")) {
        set("file-dimension", dimension);
        for (const rank of options("file-rank")) {
          set("file-rank", rank);
          if (rank === "size_average") {
            for (const mode of ["mean", "median"]) {
              average("file-average-slot", mode);
              checkChart("plot", `${dimension}/${rank}/${mode}`);
            }
          } else {
            checkChart("bar", `${dimension}/${rank}`);
          }
        }
      }
      set("file-dimension", "Project");
      set("file-rank", "count");
      equal(labels()[0], "Café", "File count ranking");
      check(rows()[0].querySelector(".value").textContent.includes(`${number(33)} files`),
        "Group file count");
      set("file-search", "CAFÉ", "input");
      equal(labels().join(","), "Café", "File search");
      set("file-search", "no such project", "input");
      check(chart.textContent.includes("No matching files"), "File search empty state");
      click("file-reset");
      equal(labels().length, 3, "File search reset");
      set("file-rank", "size_total");
      rows()[0].querySelector(".track").focus();
      const tooltip = element("chart-tooltip");
      check(!tooltip.hidden && tooltip.textContent.includes("MiB known"), "File size tooltip");
      key(document.body, "Escape");
      check(tooltip.hidden, "Escape did not dismiss tooltip");
      set("file-rank", "size_average");
      average("file-average-slot", "median");
      check(rows()[0].querySelector("svg").getAttribute("aria-label").includes("lower whisker"),
        "Median file chart has no whiskers in its accessible label");
      rows().find((row) => row.querySelector("button").textContent === "Café")
        .querySelector("button").click();
      panel("files-panel");
      equal(element("file-browser-rows").rows.length, 33, "Filtered file browser");
      element("file-browser-rows").querySelector('button[title="dominant"]').click();
      panel("file-panel");
      equal(element("file-rows").rows.length, 5, "Parent request link");
      const link = element("file-rows").querySelector("a");
      check(link.href.endsWith("/jobs/dataset-job/") && link.rel.includes("noopener"), "Job link");
    },

    saved_view() {
      for (const [dimension, control, label] of [
        ["Method", "share", "generate-dataset>R"],
        ["Output-producing tool", "producer-share", "R"],
      ]) {
        click("tab-analysis");
        set("dimension", dimension);
        set(control, "80");
        rows().find((row) => row.querySelector("button").textContent === label)
          .querySelector("button").click();
        const selected = location.hash;
        equal(element("request-rows").rows.length, 5, `80% ${dimension} drill-down`);
        set(control, "100");
        equal(element("request-rows").rows.length, 4, `100% ${dimension} drill-down`);
        history.replaceState(null, "", selected);
        window.dispatchEvent(new HashChangeEvent("hashchange"));
        panel("request-panel");
        equal(element(control).value, "80", `Restored ${dimension} threshold`);
        equal(element("detail-group").value, label, `Restored ${dimension} selection`);
        equal(element("request-rows").rows.length, 5, `Restored ${dimension} drill-down`);
      }
      click("mode-files");
      set("file-dimension", "Project");
      set("file-rank", "size_average");
      average("file-average-slot", "median");
      set("file-search", "Café", "input");
      const saved = location.hash;
      check(saved.startsWith("#view="), "Controls did not save view to URL");
      click("mode-requests");
      history.replaceState(null, "", saved);
      window.dispatchEvent(new HashChangeEvent("hashchange"));
      equal(element("analysis-unit").value, "files", "Restored file mode");
      equal(element("file-dimension").value, "Project", "Restored grouping");
      equal(element("file-rank").value, "size_average", "Restored rank");
      equal(element("average").value, "median", "Restored average");
      equal(labels().join(","), "Café", "Restored search");
      history.replaceState(null, "", "#view=%7Bdamaged");
      window.dispatchEvent(new PopStateEvent("popstate"));
      equal(element("analysis-unit").value, "requests", "Malformed view fallback");
      panel("analysis-panel");
      checkChart("plot", "default view");
    },
  };

  const failures = [];
  const name = window.reportBrowserScenario;
  try {
    scenarios[name]();
  } catch (error) {
    failures.push(`${name}: ${error.message}`);
  }
  failures.push(...window.reportBrowserErrors);
  const result = document.createElement("pre");
  result.id = "report-browser-result";
  result.dataset.status = failures.length ? "failed" : "passed";
  result.textContent = failures.join("\n") || `${name} passed`;
  document.body.append(result);
})();
