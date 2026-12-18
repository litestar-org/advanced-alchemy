"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");

const labeler = require("./labeler.js");

function loadConfig() {
  if (process.env.LABELER_CONFIG_JSON) {
    return JSON.parse(process.env.LABELER_CONFIG_JSON);
  }
  return null;
}

test("globToRegExp matches root, nested, and single-segment globs accurately", () => {
  assert.equal(labeler.globToRegExp("**/*.md").test("README.md"), true);
  assert.equal(labeler.globToRegExp("**/*.md").test("docs/guide/intro.md"), true);
  assert.equal(labeler.globToRegExp("**/*.md").test("README.mdx"), false);

  assert.equal(labeler.globToRegExp("docs/**/*").test("docs/index.rst"), true);
  assert.equal(labeler.globToRegExp("docs/**/*").test("docs/usage/index.rst"), true);
  assert.equal(labeler.globToRegExp("docs/**/*").test("other/index.rst"), false);

  assert.equal(labeler.globToRegExp("*.yml").test("codecov.yml"), true);
  assert.equal(labeler.globToRegExp("*.yml").test(".github/labeler.yml"), false);

  assert.equal(labeler.globToRegExp("advanced_alchemy/_*.py").test("advanced_alchemy/_typing.py"), true);
  assert.equal(labeler.globToRegExp("advanced_alchemy/_*.py").test("advanced_alchemy/sub/_typing.py"), false);
  assert.equal(labeler.globToRegExp("advanced_alchemy/*/_*.py").test("advanced_alchemy/service/_util.py"), true);
});

test("isInternalAuthor recognizes bots and write roles without trusting github-actions[bot]", () => {
  assert.equal(labeler.isInternalAuthor("dependabot[bot]", null), true);
  assert.equal(labeler.isInternalAuthor("all-contributors[bot]", null), true);
  assert.equal(labeler.isInternalAuthor("github-actions[bot]", null), false);
  assert.equal(labeler.isInternalAuthor("cofin", { role_name: "admin", permission: "admin" }), true);
  assert.equal(labeler.isInternalAuthor("maint", { role_name: "maintain", permission: "write" }), true);
  assert.equal(labeler.isInternalAuthor("triager", { role_name: "triage", permission: "read" }), false);
  assert.equal(labeler.isInternalAuthor("outside", null), false);
});

test("computeLabelPlan handles sync removals, origin labels, triage persistence, and merge checks", () => {
  const config = {
    labels: [
      { label: "type/feat", sync: true, matcher: { title: "^feat(\\([^)]+\\))?!?:" } },
      { label: "area/ci", sync: true, matcher: { files: { any: [".github/**/*", ".pre-commit-config.yaml"] } } },
      { label: "size: small", sync: true, matcher: { files: { count: { gte: 1, lte: 10 } } } },
      { label: "size: medium", sync: true, matcher: { files: { count: { gte: 11, lte: 25 } } } },
    ],
    checks: [
      {
        context: "No Merge check",
        description: "Disable merging when 'don't merge' label is set",
        labels: { none: ["don't merge"] },
      },
    ],
  };

  const firstExternal = labeler.computeLabelPlan(
    config,
    {
      title: "feat(ci): add workflow",
      files: [".github/workflows/ci.yml"],
      currentLabels: ["full-ci"],
    },
    { isInternal: false },
  );
  assert.deepEqual(firstExternal.toAdd, ["type/feat", "area/ci", "size: small", "pr/external", labeler.TRIAGE_LABEL]);
  assert.deepEqual(firstExternal.toRemove, []);
  assert.equal(firstExternal.statuses[0].state, "success");

  const retriagedExternal = labeler.computeLabelPlan(
    config,
    {
      title: "chore(ci): tweak workflow",
      files: Array.from({ length: 11 }, (_, idx) => `.github/workflows/f${idx}.yml`),
      currentLabels: ["type/feat", "size: small", "pr/external", "don't merge"],
    },
    { isInternal: false },
  );
  assert.deepEqual(retriagedExternal.toAdd, ["area/ci", "size: medium"]);
  assert.deepEqual(retriagedExternal.toRemove, ["type/feat", "size: small"]);
  assert.equal(retriagedExternal.statuses[0].state, "failure");

  const largeInternal = labeler.computeLabelPlan(
    config,
    {
      title: "feat: huge change",
      files: [".pre-commit-config.yaml"],
      fileCount: 26,
      currentLabels: ["pr/external"],
    },
    { isInternal: true },
  );
  assert.deepEqual(largeInternal.toAdd, ["type/feat", "area/ci", "pr/internal"]);
  assert.deepEqual(largeInternal.toRemove, ["pr/external"]);
});

test("repository .github/labeler.yml maps real paths and non-overlapping size ranges", (t) => {
  const config = loadConfig();
  if (!config) {
    t.skip("LABELER_CONFIG_JSON not set");
    return;
  }

  const labels = config.labels.map((entry) => entry.label);
  assert.equal(new Set(labels).size, labels.length, "Expected no duplicate label rules");

  const planTen = labeler.computeLabelPlan(
    config,
    {
      title: "fix(fastapi)!: adjust response handling",
      files: [
        "tests/unit/test_a.py",
        "tests/integration/test_b.py",
        "advanced_alchemy/extensions/fastapi/config.py",
        "advanced_alchemy/filters/search.py",
        ".pre-commit-config.yaml",
        "examples/app.py",
        "docs/index.rst",
        "a.py",
        "b.py",
        "c.py",
      ],
    },
    { isInternal: true },
  );
  assert.ok(planTen.toAdd.includes("type/bug"));
  assert.ok(planTen.toAdd.includes("Breaking 🔨"));
  assert.ok(planTen.toAdd.includes("area/unit-tests"));
  assert.ok(planTen.toAdd.includes("area/integration-tests"));
  assert.ok(planTen.toAdd.includes("area/fastapi"));
  assert.ok(planTen.toAdd.includes("area/filters"));
  assert.ok(planTen.toAdd.includes("area/ci"));
  assert.ok(planTen.toAdd.includes("area/example-apps"));
  assert.ok(planTen.toAdd.includes("area/docs"));
  assert.ok(planTen.toAdd.includes("size: small"));
  assert.ok(!planTen.toAdd.includes("size: medium"));
  assert.equal(planTen.statuses[0].state, "success");

  const planBlocked = labeler.computeLabelPlan(
    config,
    {
      title: "chore: wait",
      files: Array.from({ length: 11 }, (_, idx) => `file_${idx}.py`),
      currentLabels: ["don't merge"],
    },
    { isInternal: true },
  );
  assert.ok(planBlocked.toAdd.includes("size: medium"));
  assert.ok(!planBlocked.toAdd.includes("size: small"));
  assert.equal(planBlocked.statuses[0].state, "failure");
});
