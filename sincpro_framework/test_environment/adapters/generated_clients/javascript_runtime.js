/** What an answer the application refused says: the reason, stable, and its text. */
export class TestEnvironmentError extends Error {
  constructor(reason, message, status) {
    super(message);
    this.name = "TestEnvironmentError";
    this.reason = reason;
    this.status = status;
  }
}

export const ErrorKind = Object.freeze({
  Timeout: "timeout",
  ConnectionError: "connection_error",
  UnexpectedError: "unexpected_error",
});

export const LogLevel = Object.freeze({
  Debug: "debug",
  Info: "info",
  Warning: "warning",
  Error: "error",
});

export class ReturnResponse {
  constructor(response) {
    this.kind = "return_response";
    this.response = response;
  }
}

export class RaiseError {
  constructor(error, message = "") {
    this.kind = "raise_error";
    this.error = error;
    this.message = message;
  }
}

export class DelayResponse {
  constructor(seconds) {
    this.kind = "delay_response";
    this.seconds = seconds;
  }
}

export class CallOriginal {
  constructor() {
    this.kind = "call_original";
  }
}

export class LogCall {
  constructor(level = LogLevel.Info) {
    this.kind = "log_call";
    this.level = level;
  }
}

export class PauseCall {
  constructor(pauseName, maximumSeconds = 10) {
    this.kind = "pause_call";
    this.pause_name = pauseName;
    this.maximum_seconds = maximumSeconds;
  }
}

export class PythonExpression {
  constructor(source) {
    this.kind = "python_expression";
    this.source = source;
  }
}

export class PythonFunction {
  constructor(source) {
    this.kind = "python_function";
    this.source = source;
  }
}

export class SequentialBehaviors {
  constructor(behaviors) {
    this.kind = "sequential_behaviors";
    this.behaviors = behaviors;
  }
}

const DEFAULT_TIMEOUT_MILLISECONDS = 10_000;
const LOOKS_EVERY_MILLISECONDS = 50;
const NOT_ANSWERED = "NOT_ANSWERED";
const LAST_LOOK_MILLISECONDS = 1000;
/** What a look may last: what is left of the wait, and a moment for the last one to answer. */
const untilDeadline = (deadline) => AbortSignal.timeout(Math.max(deadline - Date.now(), LAST_LOOK_MILLISECONDS));
const wait = (milliseconds) => new Promise((resolve) => setTimeout(resolve, milliseconds));

/** The HTTP requests to one test environment. */
class RemoteCalls {
  constructor(address, alias, token) {
    this.address = address.replace(/\/+$/, "");
    this.alias = alias;
    this.headers = token ? { "x-sincpro-test-token": token } : {};
    this.testRun = null;
  }

  get testRunId() {
    if (this.testRun === null) {
      throw new TestEnvironmentError("TEST_RUN_NOT_OPEN", "no test run is open: call startTestRun first", 0);
    }
    return this.testRun.test_run_id;
  }

  get requestHeaders() {
    return { "x-correlation-id": this.testRunId };
  }

  async call(group, member, given = {}, signal = undefined) {
    return this.request(`${this.address}/${this.alias}/${group}/${member}`, {
      method: "POST",
      signal,
      headers: {
        "content-type": "application/json",
        ...this.headers,
        ...(this.testRun === null ? {} : this.requestHeaders),
      },
      body: JSON.stringify(given),
    });
  }

  async contract() {
    return this.request(`${this.address}/client-contract.json`, { headers: this.headers });
  }

  async request(address, options) {
    let response;
    let text;
    try {
      response = await fetch(address, options);
      text = await response.text();
    } catch (error) {
      throw new TestEnvironmentError(NOT_ANSWERED, `${address} did not answer: ${error}`, 0);
    }
    if (response.ok) return text === "" ? null : JSON.parse(text);
    let told = {};
    try {
      told = JSON.parse(text);
    } catch {
      told = { detail: text };
    }
    const errors = (told.errors ?? []).map((one) => `${one.field}: ${one.message}`);
    throw new TestEnvironmentError(
      told.reason ?? "UNKNOWN",
      [told.detail ?? told.title ?? text, ...errors].join("; "),
      response.status,
    );
  }
}

/** A method of a dependency: called, it runs in the application; given to a patch, it names itself. */
const dependencyMethod = (calls, place, member, name, parameters, notTransferable) => {
  const method = async (...given) => {
    if (notTransferable) throw new TestEnvironmentError("NOT_TRANSFERABLE", notTransferable, 0);
    const named = parameters.map((parameter, index) => [parameter, given[index]]);
    return calls.call("dependencies", `${member}_${name}`, Object.fromEntries(named.filter(([, value]) => value !== undefined)));
  };
  return Object.assign(method, { reference: { ...place, method: name } });
};

class BoundedContextExecutions {
  constructor(calls, boundedContext, useCases) {
    this.calls = calls;
    this.boundedContext = boundedContext;
    this.useCases = useCases;
  }

  async getExecutions(useCase = null, signal = undefined) {
    if (useCase !== null && !this.useCases.includes(useCase)) {
      throw new TestEnvironmentError(
        "EXECUTION_NOT_FOUND",
        `${this.boundedContext ?? "no bounded context"} has no use case ${useCase}: it has ${this.useCases.join(", ")}`,
        0,
      );
    }
    const asked = { test_run_id: this.calls.testRunId, bounded_context: this.boundedContext, use_case: useCase };
    return this.calls.call("environment", "get_executions", asked, signal);
  }

  async countExecutions(useCase) {
    return (await this.getExecutions(useCase)).length;
  }

  async wasExecuted(useCase) {
    return (await this.countExecutions(useCase)) > 0;
  }

  async getLastExecution(useCase = null) {
    const found = await this.getExecutions(useCase);
    if (found.length === 0) {
      throw new TestEnvironmentError(
        "EXECUTION_NOT_FOUND",
        `${useCase ?? "any use case"} was not executed; ${await this.whatRan()}`,
        0,
      );
    }
    return found[found.length - 1];
  }

  async getExecutionOrder() {
    return (await this.getExecutions()).map((one) =>
      this.boundedContext === null ? `${one.bounded_context}.${one.use_case}` : one.use_case,
    );
  }

  async waitUntilCompleted(useCase, options = {}) {
    const { timeoutMilliseconds = DEFAULT_TIMEOUT_MILLISECONDS, numberOfExecutions = 1 } = options;
    const deadline = Date.now() + timeoutMilliseconds;
    for (;;) {
      const over = (await this.getExecutions(useCase, untilDeadline(deadline))).filter(
        (one) => one.status !== "running",
      );
      const found = over[numberOfExecutions - 1];
      if (found !== undefined) {
        if (found.status !== "interrupted") return found;
        await wait(LOOKS_EVERY_MILLISECONDS);
        const later = await this.getExecutions(useCase, untilDeadline(deadline));
        const again = later.find((one) => one.execution_id === found.execution_id);
        return again ?? found;
      }
      if (Date.now() > deadline) {
        throw new TestEnvironmentError(
          "EXECUTION_NOT_FOUND",
          `${over.length} of ${numberOfExecutions} executions of ${useCase} were over within ` +
            `${timeoutMilliseconds} ms; ${await this.whatRan()}`,
          0,
        );
      }
      await wait(LOOKS_EVERY_MILLISECONDS);
    }
  }

  async whatRan() {
    const ran = await this.calls.call("environment", "get_executions", { test_run_id: this.calls.testRunId });
    return `what ran: ${ran.map((one) => `${one.bounded_context}.${one.use_case} (${one.status})`).join(", ") || "nothing"}`;
  }
}

class ContextProxy {
  constructor(executions) {
    this.executions = executions;
  }

  async getLastContext(useCase = null) {
    return (await this.executions.getLastExecution(useCase)).context;
  }

  async getValue(name, useCase = null) {
    const { values } = await this.getLastContext(useCase);
    if (!(name in values)) {
      throw new TestEnvironmentError(
        "CONTEXT_VALUE_NOT_FOUND",
        `the context held no ${name}: it held ${Object.keys(values).join(", ")}`,
        0,
      );
    }
    return values[name];
  }
}

class StoredValuesProxy {
  constructor(calls, section) {
    this.calls = calls;
    this.section = section;
  }

  async getValues() {
    return this.calls.call("environment", "get_stored_values", { section: this.section });
  }

  async clear() {
    await this.calls.call("environment", "clear_stored_values", { section: this.section });
  }
}

class DomainEventsProxy {
  constructor(calls) {
    this.calls = calls;
  }

  async getEvents(name = null) {
    const found = await this.calls.call("environment", "get_domain_events", { test_run_id: this.calls.testRunId });
    return name === null ? found : found.filter((one) => one.name === name);
  }

  async countEvents(name) {
    return (await this.getEvents(name)).length;
  }
}

class TestDataManager {
  constructor(calls) {
    this.calls = calls;
  }

  async populate(dataset) {
    this.calls.testRunId; // refused outside a test run: nobody would clean it
    return this.calls.call("datasets", dataset.constructor.datasetName, dataset.fields);
  }

  async clean() {
    await this.calls.call("environment", "clean_data");
  }

  async verifyUnchanged(action) {
    const before = await this.calls.call("environment", "get_data_snapshot");
    const verify = async (cause) => {
      const changes = await this.calls.call("environment", "get_data_changes", { before });
      if (changes.length > 0) {
        throw Object.assign(new TestEnvironmentError("STORED_DATA_CHANGED", changes.join("; "), 0), { cause });
      }
    };
    let answered;
    try {
      answered = await action();
    } catch (error) {
      await verify(error);
      throw error;
    }
    await verify();
    return answered;
  }

  async rejectWrites(table, action) {
    const asked = { test_run_id: this.calls.testRunId, table };
    await this.calls.call("environment", "reject_writes", asked);
    try {
      return await action();
    } finally {
      await this.calls.call("environment", "accept_writes", asked);
    }
  }
}

class TestClock {
  constructor(calls) {
    this.calls = calls;
  }

  async travelTo(moment) {
    const asked = { test_run_id: this.calls.testRunId, moment: new Date(moment).toISOString() };
    return new Date(await this.calls.call("environment", "travel_to", asked));
  }

  async advance(milliseconds) {
    const asked = { test_run_id: this.calls.testRunId, seconds: milliseconds / 1000 };
    return new Date(await this.calls.call("environment", "advance_time", asked));
  }
}

/** The methods of a dependency, or of every one its bounded context has. */
const referencesOf = (dependencies) =>
  Object.values(dependencies).flatMap((one) => (one.reference ? [one.reference] : referencesOf(one)));

class TestProxy {
  constructor(calls, dependencies, useCases) {
    this.calls = calls;
    this.dependencies = dependencies;
    const everyOne = Object.values(useCases).flatMap(([, found]) => found);
    this.executions = Object.assign(
      new BoundedContextExecutions(calls, null, everyOne),
      Object.fromEntries(
        Object.entries(useCases).map(([context, [name, found]]) => [
          name,
          new BoundedContextExecutions(calls, context, found),
        ]),
      ),
    );
    this.context = new ContextProxy(this.executions);
    this.cache = new StoredValuesProxy(calls, "cache");
    this.sessions = new StoredValuesProxy(calls, "sessions");
    this.drafts = new StoredValuesProxy(calls, "drafts");
    this.interactions = new StoredValuesProxy(calls, "interactions");
    this.domainEvents = new DomainEventsProxy(calls);
  }

  async applyMonkeyPatch({ method, behavior, maximumCalls = null, mustBeUsed = true }) {
    await this.calls.call("environment", "apply_monkey_patch", {
      test_run_id: this.calls.testRunId,
      reference: method.reference,
      behavior,
      maximum_calls: maximumCalls,
      must_be_used: mustBeUsed,
    });
  }

  async applyOutage({ dependencies, error, message = "" }) {
    await this.calls.call("environment", "apply_outage", {
      test_run_id: this.calls.testRunId,
      references: referencesOf(dependencies),
      error,
      message,
    });
  }

  async removeMonkeyPatches() {
    await this.calls.call("environment", "remove_monkey_patches", { test_run_id: this.calls.testRunId });
  }

  async getMonkeyPatches() {
    return this.calls.call("environment", "get_monkey_patches", { test_run_id: this.calls.testRunId });
  }

  async getDependencyCalls(method) {
    return this.calls.call("environment", "get_dependency_calls", {
      test_run_id: this.calls.testRunId,
      reference: method.reference,
    });
  }

  async countDependencyCalls(method) {
    return (await this.getDependencyCalls(method)).length;
  }

  async waitUntilPaused(pauseName, timeoutMilliseconds = DEFAULT_TIMEOUT_MILLISECONDS) {
    const deadline = Date.now() + timeoutMilliseconds;
    const asked = { test_run_id: this.calls.testRunId, pause_name: pauseName };
    while (!(await this.calls.call("environment", "is_call_paused", asked, untilDeadline(deadline)))) {
      if (Date.now() > deadline) {
        throw new TestEnvironmentError(
          "PAUSE_EXPIRED",
          `no call stopped at ${pauseName} within ${timeoutMilliseconds} ms`,
          0,
        );
      }
      await wait(LOOKS_EVERY_MILLISECONDS);
    }
  }

  async resumeCall(pauseName) {
    await this.calls.call("environment", "resume_call", {
      test_run_id: this.calls.testRunId,
      pause_name: pauseName,
    });
  }
}

/** A report in a few lines: what the test did one by one, what created its data as a number for each dataset. */
export const summarizeReport = (report) => {
  const created = new Map();
  for (const { dataset } of report.executions) if (dataset) created.set(dataset, (created.get(dataset) ?? 0) + 1);
  const done = report.executions.filter((one) => !one.dataset || one.error);
  return [
    `test run ${report.test_run.test_run_id}`,
    ...[...created].map(([dataset, count]) => `  ${dataset}: ${count} executions`),
    ...done.flatMap((one) => [
      `  ${one.bounded_context}.${one.use_case} ${one.status} by ${one.context.user_id ?? "nobody"}` +
        (one.error ? ` — ${one.error.type}: ${one.error.message}` : ""),
      ...one.dependency_calls.map(
        (call) =>
          `    ${call.dependency}.${call.method}${call.was_monkey_patched ? " (monkey patched)" : ""}` +
          (call.error ? ` raised ${call.error}` : ""),
      ),
    ]),
    ...report.problems.map((problem) => `  problem: ${problem}`),
    ...report.business_rule_violations.map((one) => `  business rule broken: ${one.rule}: ${JSON.stringify(one.detail)}`),
  ].join("\n");
};

class RemoteTestEnvironment {
  constructor(address, alias, token, createDependencies, useCases, contractVersion) {
    this.calls = new RemoteCalls(address, alias, token);
    this.contractVersion = contractVersion;
    this.isFinishUnanswered = false;
    this.data = new TestDataManager(this.calls);
    this.clock = new TestClock(this.calls);
    this.proxy = new TestProxy(this.calls, createDependencies(this.calls), useCases);
  }

  /** The headers that make a request part of this test. */
  get requestHeaders() {
    return this.calls.requestHeaders;
  }

  async checkReadiness() {
    const checks = [];
    try {
      const { version } = await this.calls.contract();
      const isCurrent = version === this.contractVersion;
      const detail = isCurrent ? "" : "the application changed: generate it again";
      checks.push({ name: "generated client", is_ready: isCurrent, detail });
      checks.push(...(await this.calls.call("environment", "check_readiness")).checks);
    } catch (error) {
      checks.push({ name: "test environment", is_ready: false, detail: String(error) });
    }
    return { is_ready: checks.every((one) => one.is_ready), checks };
  }

  async startTestRun(options = {}) {
    if (this.isFinishUnanswered) await this.finishTestRun();
    if (this.calls.testRun !== null) {
      throw new TestEnvironmentError("ENVIRONMENT_IN_USE", "a test run is still open here", 0);
    }
    this.calls.testRun = await this.calls.call("environment", "start_test_run", {
      holder: options.holder ?? "",
      test_run_id: options.testRunId ?? "",
    });
    return this.calls.testRun;
  }

  /** When the application does not answer, the test run stays open here: finish it again, or start the next one, which does. */
  async finishTestRun() {
    this.isFinishUnanswered = false;
    try {
      return await this.calls.call("environment", "finish_test_run", { test_run_id: this.calls.testRunId });
    } catch (error) {
      this.isFinishUnanswered = error.reason === NOT_ANSWERED;
      throw error;
    } finally {
      if (!this.isFinishUnanswered) this.calls.testRun = null;
    }
  }

  /** One test, ended whatever happens in it; one that passed fails when the environment found something wrong. */
  async runTest(holder, test) {
    const testRun = await this.startTestRun({ holder });
    let answered;
    try {
      answered = await test(testRun);
    } catch (error) {
      // An end that fails too does not hide what the test found.
      await this.finishTestRun().catch((failure) => console.error(`the test run did not end well: ${failure}`));
      throw error;
    }
    const report = await this.finishTestRun();
    const broken = report.business_rule_violations.map((one) => `${one.rule}: ${JSON.stringify(one.detail)}`);
    if (report.problems.length + broken.length > 0) {
      throw new TestEnvironmentError("TEST_RUN_FAILED", [...report.problems, ...broken].join("\n"), 0);
    }
    return answered;
  }

  async verifyBusinessRules() {
    return this.calls.call("environment", "verify_business_rules", { test_run_id: this.calls.testRunId });
  }

  async createReport() {
    return this.calls.call("environment", "create_report", { test_run_id: this.calls.testRunId });
  }
}
