"use strict";

const INTERNAL_BOTS = new Set([
  "all-contributors[bot]",
  "dependabot[bot]",
  "pre-commit-ci[bot]",
  "renovate[bot]",
]);

const INTERNAL_ROLES = new Set(["admin", "maintain", "write"]);
const TRIAGE_LABEL = "Triage Required :hospital:";

function globToRegExp(glob) {
  let regex = "^";
  let i = 0;
  while (i < glob.length) {
    if (glob.slice(i, i + 3) === "**/") {
      regex += "(?:.*/)?";
      i += 3;
    } else if (glob.slice(i, i + 2) === "**") {
      regex += ".*";
      i += 2;
    } else if (glob[i] === "*") {
      regex += "[^/]*";
      i += 1;
    } else if (glob[i] === "?") {
      regex += "[^/]";
      i += 1;
    } else {
      regex += glob[i].replace(/[.+^${}()|[\]\\]/g, "\\$&");
      i += 1;
    }
  }
  regex += "$";
  return new RegExp(regex);
}

function matchesCount(value, countRule) {
  if (countRule.eq != null && value !== countRule.eq) {
    return false;
  }
  if (countRule.gt != null && !(value > countRule.gt)) {
    return false;
  }
  if (countRule.gte != null && !(value >= countRule.gte)) {
    return false;
  }
  if (countRule.lt != null && !(value < countRule.lt)) {
    return false;
  }
  if (countRule.lte != null && !(value <= countRule.lte)) {
    return false;
  }
  return true;
}

function evaluateFilesMatcher(filesMatcher, files, fileCount) {
  if (Array.isArray(filesMatcher)) {
    const patterns = filesMatcher.map(globToRegExp);
    return files.some((file) => patterns.some((re) => re.test(file)));
  }
  if (!filesMatcher || typeof filesMatcher !== "object") {
    return false;
  }
  if (Array.isArray(filesMatcher.any)) {
    const patterns = filesMatcher.any.map(globToRegExp);
    if (!files.some((file) => patterns.some((re) => re.test(file)))) {
      return false;
    }
  }
  if (Array.isArray(filesMatcher.all)) {
    const patterns = filesMatcher.all.map(globToRegExp);
    if (!filesMatcher.all.every((_, idx) => files.some((file) => patterns[idx].test(file)))) {
      return false;
    }
  }
  if (filesMatcher.count && typeof filesMatcher.count === "object") {
    if (!matchesCount(fileCount, filesMatcher.count)) {
      return false;
    }
  }
  return true;
}

function evaluateLabelRule(rule, { title = "", files = [], fileCount = files.length } = {}) {
  const matcher = rule && rule.matcher;
  if (!matcher || typeof matcher !== "object") {
    return false;
  }
  const hasTitle = typeof matcher.title === "string";
  const hasFiles = matcher.files != null;
  if (!hasTitle && !hasFiles) {
    return false;
  }
  if (hasTitle && !new RegExp(matcher.title).test(String(title).trim())) {
    return false;
  }
  if (hasFiles && !evaluateFilesMatcher(matcher.files, files, fileCount)) {
    return false;
  }
  return true;
}

function isKnownInternalBot(login) {
  return INTERNAL_BOTS.has(String(login || "").trim());
}

function isInternalAuthor(login, permissionData) {
  if (isKnownInternalBot(login)) {
    return true;
  }
  if (!permissionData) {
    return false;
  }
  const roleName = String(permissionData.role_name || "").toLowerCase();
  return (
    INTERNAL_ROLES.has(roleName) ||
    permissionData.permission === "admin" ||
    permissionData.permission === "write"
  );
}

function evaluateCheckRule(check, finalLabels) {
  const labels = (check && check.labels) || {};
  let passed = true;
  if (Array.isArray(labels.none) && labels.none.some((name) => finalLabels.has(name))) {
    passed = false;
  }
  if (passed && Array.isArray(labels.any) && !labels.any.some((name) => finalLabels.has(name))) {
    passed = false;
  }
  if (passed && Array.isArray(labels.all) && !labels.all.every((name) => finalLabels.has(name))) {
    passed = false;
  }
  return {
    context: check.context,
    description: check.description || "",
    state: passed ? "success" : "failure",
  };
}

function computeLabelPlan(
  config,
  { title = "", files = [], fileCount = files.length, currentLabels = [] } = {},
  { isInternal = false } = {},
) {
  const currentSet = new Set(currentLabels);
  const matchedByLabel = new Map();
  const syncedLabels = new Set();

  for (const rule of (config && config.labels) || []) {
    if (!rule || !rule.label) {
      continue;
    }
    const matched = evaluateLabelRule(rule, { title, files, fileCount });
    matchedByLabel.set(rule.label, Boolean(matchedByLabel.get(rule.label)) || matched);
    if (rule.sync) {
      syncedLabels.add(rule.label);
    }
  }

  const toAdd = [];
  const toRemove = [];
  const finalLabels = new Set(currentSet);

  for (const [label, matched] of matchedByLabel.entries()) {
    if (matched) {
      if (!currentSet.has(label)) {
        toAdd.push(label);
      }
      finalLabels.add(label);
    } else if (syncedLabels.has(label) && currentSet.has(label)) {
      toRemove.push(label);
      finalLabels.delete(label);
    }
  }

  if (isInternal) {
    if (!currentSet.has("pr/internal")) {
      toAdd.push("pr/internal");
    }
    finalLabels.add("pr/internal");
    if (currentSet.has("pr/external")) {
      toRemove.push("pr/external");
      finalLabels.delete("pr/external");
    }
  } else {
    const alreadyExternal = currentSet.has("pr/external");
    if (!alreadyExternal) {
      toAdd.push("pr/external");
      if (!currentSet.has(TRIAGE_LABEL)) {
        toAdd.push(TRIAGE_LABEL);
      }
      finalLabels.add(TRIAGE_LABEL);
    }
    finalLabels.add("pr/external");
    if (currentSet.has("pr/internal")) {
      toRemove.push("pr/internal");
      finalLabels.delete("pr/internal");
    }
  }

  const statuses = ((config && config.checks) || [])
    .filter((check) => check && check.context)
    .map((check) => evaluateCheckRule(check, finalLabels));

  return { toAdd, toRemove, statuses };
}

module.exports = {
  TRIAGE_LABEL,
  computeLabelPlan,
  evaluateCheckRule,
  evaluateLabelRule,
  globToRegExp,
  isInternalAuthor,
  isKnownInternalBot,
};
