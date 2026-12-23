/** What an answer the application refused says: the reason, stable, and its text. */
export declare class TestEnvironmentError extends Error {
  readonly reason: string;
  readonly status: number;
}

/** The errors any dependency may raise. */
export declare const ErrorKind: {
  readonly Timeout: "timeout";
  readonly ConnectionError: "connection_error";
  readonly UnexpectedError: "unexpected_error";
};
export type ErrorKind = (typeof ErrorKind)[keyof typeof ErrorKind];

export declare const LogLevel: {
  readonly Debug: "debug";
  readonly Info: "info";
  readonly Warning: "warning";
  readonly Error: "error";
};
export type LogLevel = (typeof LogLevel)[keyof typeof LogLevel];

/** Answers `response`, read as what the method says it answers. */
export declare class ReturnResponse<Response> {
  readonly kind: "return_response";
  readonly response: Response;
  constructor(response: Response);
}
/** Raises an `ErrorKind`, or one of the dependency's own errors. */
export declare class RaiseError<DependencyError extends string = ErrorKind> {
  readonly kind: "raise_error";
  readonly error: DependencyError;
  readonly message: string;
  constructor(error: DependencyError, message?: string);
}
/** Waits, then runs the method. */
export declare class DelayResponse {
  readonly kind: "delay_response";
  readonly seconds: number;
  constructor(seconds: number);
}
/** Runs the method: a step of `SequentialBehaviors`. */
export declare class CallOriginal {
  readonly kind: "call_original";
  constructor();
}
/** Runs the method and logs its arguments, its response and how long it took. */
export declare class LogCall {
  readonly kind: "log_call";
  readonly level: LogLevel;
  constructor(level?: LogLevel);
}
/** Stops before running the method until `resumeCall(pauseName)`. */
export declare class PauseCall {
  readonly kind: "pause_call";
  readonly pause_name: string;
  readonly maximum_seconds: number;
  constructor(pauseName: string, maximumSeconds?: number);
}
/** Answers what a Python lambda answers: `lambda request: {"approved": request.amount < 100}`. */
export declare class PythonExpression {
  readonly kind: "python_expression";
  readonly source: string;
  constructor(source: string);
}
/** Runs a whole Python function, `def replacement(…)`: only where the environment allows it. */
export declare class PythonFunction {
  readonly kind: "python_function";
  readonly source: string;
  constructor(source: string);
}
export type SingleBehavior<Response, DependencyError extends string> =
  | ReturnResponse<Response>
  | RaiseError<DependencyError>
  | DelayResponse
  | CallOriginal
  | LogCall
  | PauseCall
  | PythonExpression
  | PythonFunction;
/** One behavior for each call, in order; the last one for every call after. */
export declare class SequentialBehaviors<Response = never, DependencyError extends string = never> {
  readonly kind: "sequential_behaviors";
  readonly behaviors: ReadonlyArray<SingleBehavior<Response, DependencyError>>;
  constructor(behaviors: ReadonlyArray<SingleBehavior<Response, DependencyError>>);
}

export interface MethodReference {
  readonly bounded_context: string;
  readonly dependency: string;
  readonly method: string;
}
/** A method of a dependency: called, it runs in the application; given to a patch, it names itself. */
export type DependencyMethod<Parameters extends unknown[], Response, DependencyError extends string> = ((
  ...given: Parameters
) => Promise<Response>) & {
  readonly reference: MethodReference;
  /** The errors it raises, for the types alone. */
  readonly errors?: DependencyError;
};

export interface MonkeyPatch<Response, DependencyError extends string> {
  method: DependencyMethod<never, Response, DependencyError>;
  behavior:
    | SingleBehavior<NoInfer<Response>, NoInfer<DependencyError>>
    | SequentialBehaviors<NoInfer<Response>, NoInfer<DependencyError>>;
  /** How many calls it stands for; the method runs again after. */
  maximumCalls?: number;
  /** Whether the test fails when no call ever reached it: it does, unless `false`. */
  mustBeUsed?: boolean;
}

/** The executions of one bounded context in this test. */
export interface BoundedContextExecutions<UseCase extends string> {
  getExecutions(useCase?: UseCase): Promise<Execution[]>;
  countExecutions(useCase: UseCase): Promise<number>;
  wasExecuted(useCase: UseCase): Promise<boolean>;
  getLastExecution(useCase?: UseCase): Promise<Execution>;
  getExecutionOrder(): Promise<string[]>;
  waitUntilCompleted(
    useCase: UseCase,
    options?: { timeoutMilliseconds?: number; numberOfExecutions?: number },
  ): Promise<Execution>;
}
export interface ContextProxy<UseCase extends string> {
  getLastContext(useCase?: UseCase): Promise<ExecutionContext>;
  getValue(name: string, useCase?: UseCase): Promise<unknown>;
}
export interface StoredValuesProxy {
  getValues(): Promise<Record<string, unknown>>;
  clear(): Promise<void>;
}
export interface DomainEventsProxy {
  getEvents(name?: string): Promise<StoredDomainEvent[]>;
  countEvents(name: string): Promise<number>;
}

/** A dataset of the application, by what it creates. */
export interface Dataset<Result> {
  /** What it creates, for the types alone. */
  readonly result?: Result;
}
export interface TestDataManager {
  populate<Result>(dataset: Dataset<Result>): Promise<Result>;
  clean(): Promise<void>;
  /** Every row and every file, after `action`, as it was before it: `STORED_DATA_CHANGED` says what is not. */
  verifyUnchanged<Result>(action: () => Promise<Result>): Promise<Result>;
  /** Every write of this test to `table` fails while `action` runs, in every process of the application. */
  rejectWrites<Result>(table: string, action: () => Promise<Result>): Promise<Result>;
}

/** The day and the hour of the application, for one test. The browser keeps its own: Playwright's `page.clock`. */
export interface TestClock {
  /** Every process goes on from `moment`, and is back at the real one after the test; answers what it is now. */
  travelTo(moment: Date | string): Promise<Date>;
  advance(milliseconds: number): Promise<Date>;
}

/** What is down: a bounded context's dependencies, or one of them, and what each of its methods raises. */
export interface Outage {
  readonly dependencies: object;
  readonly error: string;
  readonly message?: string;
}

/** The facade of the application under test. */
export interface TestProxy<Dependencies, Executions, UseCase extends string> {
  readonly dependencies: Dependencies;
  readonly executions: Executions;
  readonly context: ContextProxy<UseCase>;
  readonly cache: StoredValuesProxy;
  readonly sessions: StoredValuesProxy;
  readonly drafts: StoredValuesProxy;
  /** The interactions people have open. */
  readonly interactions: StoredValuesProxy;
  readonly domainEvents: DomainEventsProxy;
  applyMonkeyPatch<Response, DependencyError extends string>(
    monkeyPatch: MonkeyPatch<Response, DependencyError>,
  ): Promise<void>;
  /** A whole bounded context, or one dependency, down for this test alone: each of its methods raises. A test
   *  in which nothing met it fails. */
  applyOutage(outage: Outage): Promise<void>;
  removeMonkeyPatches(): Promise<void>;
  getMonkeyPatches(): Promise<AppliedMonkeyPatch[]>;
  getDependencyCalls(method: { readonly reference: MethodReference }): Promise<DependencyCall[]>;
  countDependencyCalls(method: { readonly reference: MethodReference }): Promise<number>;
  waitUntilPaused(pauseName: string, timeoutMilliseconds?: number): Promise<void>;
  resumeCall(pauseName: string): Promise<void>;
}

export interface TestEnvironmentReadiness extends ReadinessReport {
  is_ready: boolean;
}

/** A report in a few lines, for the output of a failed test. */
export declare const summarizeReport: (report: TestReport) => string;

/** The application under test, in another process. */
declare class RemoteTestEnvironment<Dependencies, Executions, UseCase extends string> {
  readonly data: TestDataManager;
  readonly clock: TestClock;
  readonly proxy: TestProxy<Dependencies, Executions, UseCase>;
  /** The headers that make a request part of this test. */
  get requestHeaders(): Record<string, string>;
  checkReadiness(): Promise<TestEnvironmentReadiness>;
  startTestRun(options?: { holder?: string; testRunId?: string }): Promise<TestRun>;
  finishTestRun(): Promise<TestReport>;
  /** One test, ended whatever happens in it. */
  runTest<Result>(holder: string, test: (testRun: TestRun) => Promise<Result>): Promise<Result>;
  verifyBusinessRules(): Promise<BusinessRuleViolation[]>;
  createReport(): Promise<TestReport>;
}
