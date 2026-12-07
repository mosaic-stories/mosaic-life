# Privacy Requests About a Byline, Words or a Source

Runbook for support. It covers requests that arrive at support@mosaiclife.me from the public page at `/privacy` (section "If your name or words are in someone's story"). The requester may have no account and may not know which story they mean. The wording the public sees lives in `apps/web/src/features/story/components/privacyRequestCopy.ts`. If you change a promise here, change it there too.

## What people can ask for

| Request | Meaning |
|---|---|
| Correct or remove a byline | A story's "Told by" names a person, and the name is wrong or they would rather it were not there |
| Redact words | Particular words they said are in a story and they want them taken out |
| Withdraw a source | Something they shared, such as an interview or recording, should no longer be used as a source |

## Rules that never bend

1. **Intake is not access.** Sending a request grants no access to any story or legacy and changes no content. Nothing is changed until step 4.
2. **Verify privately first.** Do not confirm that a story, legacy, recording or person exists, and do not quote or describe private material, until the requester has been verified and their link to the material is established. The acknowledgement in step 1 is the same whether or not the material exists.
3. **Other contributors count.** Redacting or withdrawing can remove another contributor's work. Look at who else wrote or added to the material before acting.
4. **Reply privately.** The outcome goes only to the verified requester, by email, never in a public place and never through a story, comment or notification.

## Steps

### 1. Acknowledge (same day)

Send a short reply that confirms receipt and asks the questions needed to verify. Say nothing about whether any story, legacy or person matches. Suggested text:

> Thank you for writing. We have your request and we will look at it carefully. To make sure we help the right person, could you tell us your full name, how you are connected to the person or family involved, and what you would like us to do? We will not be able to tell you anything about private material until we have checked, and nothing will change in the meantime.

Do not ask for a story link as a condition. They may offer one, and it can help, but it is optional.

### 2. Verify the requester

- Confirm the requester controls the email address they wrote from (reply-to-address round trip is enough).
- Ask for details only the person would know, such as when and where they spoke to the storyteller, or the name they were given as teller. Do not offer these details yourself.
- Find the material using an admin database session, not the product UI. Inspect only what the request needs: the story, its teller (`person_id`), who added it, and any source it was gathered from.
- If the requester cannot be tied to the material, reply privately that we cannot act on the request as written and invite more detail. Do not say whether the material exists.

### 3. Review the others involved

- For a byline: the person who added the story (the author) and the legacy's other contributors. A teller can already clear their own name if they have an account (see the `story-tellers` capability), so most account-less cases are corrections made by the author.
- For redaction: other contributors whose words surround or rely on the passage, and whether the words are quoted elsewhere (other stories, versions, derived content).
- For a source withdrawal: stories and knowledge claims gathered from that source.
- Contact affected authors through the product's normal member notices or their account email. Tell them only what they need to decide: which passage or source, and that its owner has asked for it to be taken out. Do not reveal the requester's identity or details to them unless the requester agreed.

### 4. Decide and act

Record the decision in the request thread, then act through the application where it supports the action, and through a reviewed operational change otherwise. Production changes follow the usual rules: no ad hoc edits to CDK-owned resources, and data fixes are scripted and kept in the repository or the request record.

- **Byline:** clear or correct the teller on the story. If the person record is now unused, the system removes it when its last story, photo tag or legacy is gone.
- **Redaction:** the author edits the story, or support edits it with the author's agreement. Make sure earlier versions that show the words are handled too.
- **Source withdrawal:** stop using the source and remove what was drawn from it, with the author's agreement where other people's work is affected.

If contributors disagree, favor the requester's right to not be named or quoted, find the smallest change that satisfies it (for example, remove the name but keep the story), and explain the outcome to everyone concerned in terms that reveal nothing private.

### 5. Reply with the outcome

Reply privately to the verified requester with what was done, what was not and why, in plain, warm language. Keep the record of the request for audit, but without copies of the private material.

## Targets

- Acknowledge within one business day.
- Outcome within 30 days, or tell the requester why more time is needed.

## See also

- OpenSpec change `story-told-by` (capability `story-tellers`, requirement "A person can request privacy review without an account")
- The public Privacy Policy page, `apps/web/src/pages/PrivacyPolicy.tsx`, for the wording requesters see
