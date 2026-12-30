"""What a project holds to send and hear events: `Publisher` / `AsyncPublisher` and
`Subscriber` / `AsyncSubscriber`, facades over the services, and the `Forwarding` that holds a
publisher's messages and sends them in order.

    Publisher(queue).publish(event)                      ->  None
    Publisher(queue, forwarding=True).publish(event)     ->  Future[Forwarded]
"""
