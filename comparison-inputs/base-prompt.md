# Base prompt template

Both implementations send the same three parts to the agent model, in this order,
with nothing added:

```
1. system   : the upstream policy, verbatim
              (vendor/tau2-bench/data/tau2/domains/retail/policy.md, 6699 chars)
2. tools    : the upstream tool catalogue as OpenAI function schemas
              (15 tools, from Environment.get_tools)
3. messages : the conversation, tool calls paired with their results
```

## Exact wording used here

```
You are a customer service agent. Follow this policy exactly.

<policy text, unmodified>
```

Nothing else. No "you are an expert", no output-format instruction, no examples,
no per-task hint. The baseline arm (B) sends the full catalogue and the full
visible history.

## What the strategies may change

| Module | May change | Must not change |
| --- | --- | --- |
| R | which tools appear in part 2 | the policy text |
| C | the state block appended after the policy, and the history window | the policy text itself |
| V | nothing in the prompt; it acts at the tool boundary | the prompt |

C appends its state block *after* the complete policy, separated by a blank line,
and the policy itself is never edited or truncated. That is asserted by
`test_the_policy_is_sent_verbatim_plus_the_state`.

## Differences to record

If the other implementation uses a different system message, a different tool
schema rendering, or a different history window at baseline, write it down next to
the results. The comparison is only meaningful for the parts that match.
