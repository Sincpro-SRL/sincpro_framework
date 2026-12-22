/** What a TypeScript test writes: it only has to compile — `// @ts-expect-error` is each mistake caught. */
import {
  ErrorKind,
  PaymentGatewayError,
  PaymentsTestEnvironment,
  PendingPaymentDataset,
  RaiseError,
  ReturnResponse,
  SequentialBehaviors,
} from "./payments_test_environment.js";

export async function aPaymentIsRejected(address: string): Promise<void> {
  const environment = new PaymentsTestEnvironment({ address });
  const payment = await environment.data.populate(new PendingPaymentDataset({ amount: 150 }));
  const memberName: string = payment.member_name;
  const { payments, paymentQueries } = environment.proxy.dependencies;
  const { paymentGateway, repository } = payments;
  await environment.proxy.applyMonkeyPatch({
    method: paymentGateway.chargePayment,
    behavior: new ReturnResponse({ is_approved: false, authorization_code: memberName }),
    maximumCalls: 1,
  });
  await environment.proxy.applyMonkeyPatch({
    method: paymentGateway.chargePayment,
    behavior: new SequentialBehaviors([new RaiseError(ErrorKind.Timeout), new RaiseError(PaymentGatewayError.InsufficientFunds)]),
  });
  await environment.proxy.applyMonkeyPatch({ method: repository.save, behavior: new RaiseError(ErrorKind.Timeout) });
  const count: number = await environment.proxy.executions.payments.countExecutions("CommandChargePayment");
  const status: "pending" | "paid" | "rejected" = await paymentQueries.getPaymentStatus(payment.payment_id);
  const [call] = await environment.proxy.getDependencyCalls(paymentGateway.chargePayment);
  const user: string | null = (await environment.proxy.context.getLastContext("CommandChargePayment")).user_id;
  const drafts: Record<string, unknown> = await environment.proxy.interactions.getValues();
  await environment.proxy.applyOutage({ dependencies: payments, error: ErrorKind.Timeout });
  await environment.proxy.applyOutage({ dependencies: paymentGateway, error: PaymentGatewayError.InsufficientFunds });
  const rejected: string = await environment.data.rejectWrites("payment", async () => "done");
  void rejected;
  const later: Date = await environment.clock.advance(60_000);
  await environment.clock.travelTo(later);
  const unchanged: number = await environment.data.verifyUnchanged(async () => 1);
  void [drafts, unchanged];
  void [count, status, call?.arguments, user];

  // @ts-expect-error the gateway is of payments
  void environment.proxy.dependencies.paymentGateway;
  // @ts-expect-error the bank does not answer this
  await environment.proxy.applyMonkeyPatch({ method: paymentGateway.chargePayment, behavior: new ReturnResponse({ approved: true }) });
  // @ts-expect-error the bank raises no such error
  await environment.proxy.applyMonkeyPatch({ method: paymentGateway.chargePayment, behavior: new RaiseError("NoMoney") });
  // @ts-expect-error an outage says what it raises
  await environment.proxy.applyOutage({ dependencies: payments });
  // @ts-expect-error payments has no such use case
  await environment.proxy.executions.payments.countExecutions("CommandNotifyMember");
  // @ts-expect-error the dataset has no such field
  new PendingPaymentDataset({ quantity: 1 });
}
