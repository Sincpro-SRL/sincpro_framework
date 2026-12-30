"""Plugins: what adds something of its own to an application, and nothing else needs.

    plugins.auth                 who is calling, what they may do, their accounts and sessions
    plugins.tenancy              several customers in one service, each with its own data
    plugins.conversations        what people say about a record, and in chats of their own
    plugins.pipelines            an ApplicationService that is the order of its steps
    plugins.runtime_use_cases    use cases a project writes while it runs

One that is deleted takes a feature away, and the rest goes on working. Each is imported by its own
path, and brings its layers, its tables and its words.
"""
