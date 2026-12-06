# Bridger integration

Passrail and Bridger are separate projects with separate responsibilities.

- **Passrail** coordinates durable work.
- **Bridger** provides controlled machine execution for an AI/client.

Neither is required by the other.

Public Bridger repository:

https://github.com/TheSpyglassofOdysseus/bridger

## Why combine them?

A scheduled worker can:

1. claim durable work from Passrail;
2. re-read canonical project authority;
3. construct one exact machine-execution request;
4. ask Passrail to mint a short-lived grant from the live claim;
5. send the request + grant to a local Bridger execution boundary;
6. settle Passrail from the verified result;
7. use `UNKNOWN_OUTCOME` if execution became ambiguous.

This separates **coordination authority** from **machine execution authority**.

## Grant boundary

The Passrail grant is HMAC-authenticated and binds:

- Passrail item identity;
- envelope hash;
- current attempt;
- execution ID;
- tool;
- canonical request digest;
- requested risk class;
- audience;
- expiry.

The grant expires no later than the claim lease.

The raw Passrail claim capability is not sent to Bridger.

## Important

The Passrail repository does not install or configure Bridger.

The Bridger repository does not require Passrail for normal interactive use.

Start by proving both components independently. Add direct durable execution only after:

- Passrail health is clean;
- Bridger's local execution boundary is healthy;
- the grant-signing key is protected;
- the worker re-validates canonical project authority;
- ambiguous execution is fenced as `UNKNOWN_OUTCOME` rather than replayed blindly.

## Public integration surface

Passrail exposes the grant-minting library operation. Bridger contains the corresponding direct execution/verification implementation.

Treat their public architecture/security docs as the source of truth for the exact release pair you deploy.

## Share your experience

What worker handoff or scheduled workflow are you coordinating? What recovery behavior would help? [Leave a comment in Discussions](https://github.com/TheSpyglassofOdysseus/passrail/discussions/1). Please omit credentials, private data and sensitive infrastructure details.
