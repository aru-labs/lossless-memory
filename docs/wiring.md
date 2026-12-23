# How COREGRAM connects a conversation

## Follow one spoken request

When you speak on a phone or desktop, COREGRAM checks which agent you selected. A shared agent ID connects that selection to the agent's conversation history, model settings, and tool permissions across hosts.

```mermaid
flowchart TD
    Mic["Phone or desktop microphone"] --> ASR["Speech recognition"]
    ASR -->|Transcript| Host["Conversation host"]
    Registry["Agent registry"] -->|Shared agent ID| Host
    Host <-->|History and permitted records| Memory["Memory and recall"]
    Host <-->|Authorized calls and results| Tools["Tools"]
    Host <-->|Context and reply| Model["Selected model"]
    Host -->|Final reply| Chat["Chat display and history"]
    Host -->|When speech is enabled| Voice["Speech synthesis"]
    Voice --> Speaker["Selected audio output"]
```

For example, if you switch agents while recording in the shared CLI, COREGRAM checks the selection again before delivery. It rejects the recording if the selection changed, even if you switched back.

## What you can swap

The counts below are **registered options** in this installation. You can change the voice independently of the recognizer, or switch models while keeping the same agent identity.

```mermaid
flowchart LR
    Catalog["Plugin registry"] --> Input["Speech recognition: 6 registered options"]
    Catalog --> Output["Speech synthesis: 7 registered options"]
    Catalog --> Models["Model adapters"]
    Catalog --> Usage["Usage tracking"]
    Catalog --> Watch["Service monitoring"]
    Models --> Local["Local inference"]
    Models --> Remote["Provider APIs and command-line clients"]
    Usage --> Meter["Usage display"]
    Watch --> Status["Service status indicators"]
```

Each plugin declares the interface it supports. A new engine can reuse an existing adapter when its protocol matches. A different protocol needs its own adapter.
