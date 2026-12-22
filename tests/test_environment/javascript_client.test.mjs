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
    const { paymentGateway, paymentQueries } = environment.proxy.dependencies;
    await environment.proxy.applyMonkeyPatch({
      method: paymentGateway.chargePayment,
      behavior: new ReturnResponse({ is_approved: false }),
      maximumCalls: 1,
    });

    assert.equal((await (await charge(payment.payment_id)).json()).status, "rejected");
    assert.equal(await paymentQueries.getPaymentStatus(payment.payment_id), "rejected");
    assert.equal(await environment.proxy.executions.payments.countExecutions("CommandChargePayment"), 1);
    const [call] = await environment.proxy.getDependencyCalls(paymentGateway.chargePayment);
    assert.equal(call.arguments.request.amount, 80);
    assert.equal(call.was_monkey_patched, true);
  }));

test("the bank fails once and answers after", () =>
  environment.runTest("the bank fails once", async () => {
    const payment = await environment.data.populate(new PendingPaymentDataset());
    await environment.proxy.applyMonkeyPatch({
      method: environment.proxy.dependencies.paymentGateway.chargePayment,
      behavior: new SequentialBehaviors([new RaiseError(ErrorKind.Timeout), new CallOriginal()]),
    });

    assert.equal((await charge(payment.payment_id)).ok, false);
    assert.equal((await charge(payment.payment_id)).ok, true);
    const notified = await environment.proxy.executions.notifications.waitUntilCompleted("CommandNotifyMember");
    assert.equal(notified.status, "completed");
  }));

test("a patch nobody used fails the test", () =>
  assert.rejects(
    environment.runTest("nothing is charged", () =>
      environment.proxy.applyMonkeyPatch({
        method: environment.proxy.dependencies.paymentGateway.chargePayment,
        behavior: new RaiseError(PaymentGatewayError.InsufficientFunds),
      }),
    ),
    /never used/,
  ));
