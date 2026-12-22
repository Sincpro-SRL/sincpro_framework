/** The generated client from JavaScript, on the running system: run by test_generated_clients.py. */
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  CallOriginal,
  ErrorKind,
  PaymentGatewayError,
  PaymentsTestEnvironment,
  PendingPaymentDataset,
  RaiseError,
  ReturnResponse,
  SequentialBehaviors,
  summarizeReport,
} from "./payments_test_environment.js";

const environment = new PaymentsTestEnvironment({
  address: process.env.TEST_ENVIRONMENT_ADDRESS,
  token: "the-token",
});
const charge = (paymentId) =>
  fetch(`${process.env.PAYMENTS_ADDRESS}/payments/${paymentId}/charge`, {
    method: "POST",
    headers: environment.requestHeaders,
  });

test("the environment is ready", async () => {
  assert.deepEqual((await environment.checkReadiness()).checks.filter((one) => !one.is_ready), []);
});

test("a payment the bank refuses is rejected", () =>
  environment.runTest("a payment the bank refuses", async () => {
    const payment = await environment.data.populate(new PendingPaymentDataset({ amount: 80 }));
    const { payments, paymentQueries } = environment.proxy.dependencies;
    await environment.proxy.applyMonkeyPatch({
      method: payments.paymentGateway.chargePayment,
      behavior: new ReturnResponse({ is_approved: false }),
      maximumCalls: 1,
    });

    assert.equal((await (await charge(payment.payment_id)).json()).status, "rejected");
    assert.equal(await paymentQueries.getPaymentStatus(payment.payment_id), "rejected");
    assert.equal(await environment.proxy.executions.payments.countExecutions("CommandChargePayment"), 1);
    const [call] = await environment.proxy.getDependencyCalls(payments.paymentGateway.chargePayment);
    assert.equal(call.arguments.request.amount, 80);
    assert.equal(call.was_monkey_patched, true);
    const summary = summarizeReport(await environment.createReport());
    assert.match(summary, /PendingPaymentDataset: 1 executions/);
    assert.doesNotMatch(summary, /CommandCreatePayment/);
    assert.match(summary, /payments\.CommandChargePayment completed by nobody/);
    assert.match(summary, /payments\.payment_gateway\.charge_payment \(monkey patched\)/);
  }));

test("the bank fails once and answers after", () =>
  environment.runTest("the bank fails once", async () => {
    const payment = await environment.data.populate(new PendingPaymentDataset());
    await environment.proxy.applyMonkeyPatch({
      method: environment.proxy.dependencies.payments.paymentGateway.chargePayment,
      behavior: new SequentialBehaviors([new RaiseError(ErrorKind.Timeout), new CallOriginal()]),
    });

    assert.equal((await charge(payment.payment_id)).ok, false);
    assert.equal((await charge(payment.payment_id)).ok, true);
    const notified = await environment.proxy.executions.notifications.waitUntilCompleted("CommandNotifyMember");
    assert.equal(notified.status, "completed");
  }));

test("a context is down, and a table takes nothing", () =>
  environment.runTest("a context is down", async () => {
    const payment = await environment.data.populate(new PendingPaymentDataset());
    await environment.data.verifyUnchanged(() =>
      environment.data.rejectWrites("payment", async () => {
        assert.equal((await charge(payment.payment_id)).ok, false);
      }),
    );
    await environment.proxy.applyOutage({
      dependencies: environment.proxy.dependencies.payments,
      error: ErrorKind.ConnectionError,
    });
    assert.equal((await charge(payment.payment_id)).ok, false);
    await environment.proxy.removeMonkeyPatches();
    assert.equal((await charge(payment.payment_id)).ok, true);
    await environment.proxy.executions.notifications.waitUntilCompleted("CommandNotifyMember");
  }));

test("the application is at the moment the test says", () =>
  environment.runTest("the last night of the year", async () => {
    const today = async () => (await (await fetch(`${process.env.PAYMENTS_ADDRESS}/today`)).json()).slice(0, 4);
    await environment.clock.travelTo("2031-12-31T23:50:00Z");
    assert.equal(await today(), "2031");
    assert.equal((await environment.clock.advance(20 * 60_000)).getUTCFullYear(), 2032);
    assert.equal(await today(), "2032");
  }));

test("a patch nobody used fails the test", () =>
  assert.rejects(
    environment.runTest("nothing is charged", () =>
      environment.proxy.applyMonkeyPatch({
        method: environment.proxy.dependencies.payments.paymentGateway.chargePayment,
        behavior: new RaiseError(PaymentGatewayError.InsufficientFunds),
      }),
    ),
    /never used/,
  ));

test("what a refused use case must leave as it was", () =>
  environment.runTest("nothing changes", async () => {
    const payment = await environment.data.populate(new PendingPaymentDataset({ amount: 80 }));
    const { payments, paymentQueries } = environment.proxy.dependencies;

    assert.equal(await environment.data.verifyUnchanged(() => paymentQueries.getPaymentStatus(payment.payment_id)), "pending");
    await assert.rejects(
      environment.data.verifyUnchanged(() => charge(payment.payment_id)),
      (error) => error.reason === "STORED_DATA_CHANGED" && /table payments?: 1 added or changed, 1 no longer/.test(error.message),
    );
    assert.equal(await environment.proxy.countDependencyCalls(payments.paymentGateway.chargePayment), 1);
  }));
