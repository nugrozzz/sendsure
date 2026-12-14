# SendSure — Check Before You Send

**Most people don't lose crypto to hackers. They lose it to a paste.**
The wrong address. A program address copied from a block explorer. A
token account that can only hold a different token. A 3% transfer fee
nobody mentioned. SendSure checks a Solana send *before* it happens
and explains it the way a careful friend would — no jargon, no
scores, just: who is this, what actually arrives, and should you
press send?

Built for the **Superteam Earn × CoinGecko "Long Tail" hackathon,
Consumer Apps track**.

- **Who are you actually sending to?** SendSure classifies the
  recipient live on-chain: normal wallet, brand-new address, program
  address ("STOP — money sent here is usually gone"), the token
  itself, or a token account for the wrong token — and tells you the
  right address when there is one.
- **What will actually arrive?** Token-2022 transfer-fee preview
  (gross → fee → net, in token units and in your currency), the
  one-time account-creation deposit for first-time recipients, and
  plain-language notes on issuer powers like permanent delegates and
  transfer hooks.
- **In your money, not just tokens.** Amounts and values in USD, EUR,
  or IDR (Indonesian formatting included) via CoinGecko — you can
  even type "send Rp500.000 worth of USDC".
- **A shareable send card.** Every check produces a clean standalone
  HTML card with a Solana Pay QR code your wallet app can scan. For a
  dangerous address, SendSure refuses to make the QR code at all.
- **After sending:** paste the transaction signature and get a
  plain-language confirmation of what moved, between whom, and what
  the network fee was.
- **Read-only, always.** SendSure never asks for, stores, or uses a
  private key or seed phrase. It cannot sign or send anything — it
  checks and prepares the send; your own wallet app does the sending.
- **Zero dependencies.** A single Python file, standard library only
  — including the QR encoder, written from the QR specification and
  verified against a reference decoder.

## Quickstart

Requirements: Python 3.9+ (standard library only — nothing to install).

```bash
git clone <this-repo>
cd sendsure

# 1. Check a send: 50 USDC to a wallet, values shown in rupiah
python3 sendsure.py check 9WzDXwBbmkg8ZTbNMqUxvQRAyrZzDsGYdLVL9zYtAWWM \
    --token USDC --amount 50 --fiat IDR

# 2. Or think in your own currency: "send Rp500.000 worth of USDC"
python3 sendsure.py check <recipient-address> \
    --token USDC --fiat-amount 500000 --fiat IDR

# 3. Catch a dangerous paste (a program address):
python3 sendsure.py check JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4 \
    --token USDC --amount 50

# 4. Preview a token that takes a 3% fee on every transfer
#    (any token works — paste its mint address):
python3 sendsure.py check <recipient-address> \
    --token HcRLc9VDgjLeK154xDawfb1dmVJ98DoSqcwTHGqiDeJR --amount 1000

# 5. After sending, confirm what actually happened:
python3 sendsure.py confirm <transaction-signature>
```

Every `check` prints the verdict in the terminal and saves a
shareable HTML card (`sendsure-card.html`, change with `--card`,
skip with `--no-card`). Exit code is `3` when the verdict is STOP,
so scripts can refuse dangerous sends automatically.

Tokens: `SOL`, `USDC`, `USDT`, `PYUSD`, `USDG`, `BONK`, `JUP`, `WIF`,
`POPCAT` by symbol — or paste any mint address; SendSure reads its
decimals, fee config, and on-chain name/symbol itself.

## What the verdicts mean

| Verdict | Meaning |
|---|---|
| ✓ Looks good | Normal wallet, full amount arrives, nothing surprising. QR code included. |
| ! Read the notes | Sendable, but something deserves a look: brand-new address, transfer fee, first-receive account cost, issuer powers. QR code included. |
| ✕ Do not send | Program address, the token itself, wrong-token account, frozen account, non-transferable token, or an amount too small to open a new account. **No QR code is generated.** |

## How CoinGecko API is used

CoinGecko is SendSure's price layer — the thing that turns token
amounts into money a non-crypto person understands:

- **Fiat values on every card** (USD/EUR/IDR) come from the
  `simple/price` endpoint for known tokens and the
  `coins/solana/contract/{mint}` endpoint for any other mint, so
  arbitrary tokens still get priced.
- **Fiat-first amounts:** `--fiat-amount 500000 --fiat IDR` converts
  "send five hundred thousand rupiah worth" into the exact token
  amount at the live CoinGecko price.
- **Fee values** in transaction confirmations are priced the same way.
- Attribution ("Prices by CoinGecko") is printed on every terminal
  card, HTML card, and confirmation that uses a CoinGecko price.

SendSure runs on the keyless public endpoint by default. If
`COINGECKO_API_KEY` is set (hackathon builders could claim a
complimentary Analyst key from the Long Tail listing), the Pro
endpoint is used and only raises rate limits — the key is read from
the environment and never stored or printed. See `.env.example`. If
CoinGecko has no price for a token, SendSure falls back to a
DexScreener USD price and labels it as such.

## How Solana is used

Everything about the recipient and the token is read live from
Solana mainnet via public JSON-RPC (`getMultipleAccounts`,
`getEpochInfo`, `getMinimumBalanceForRentExemption`,
`getTransaction`) — no API key needed, with endpoint fallback because
free public RPCs rate-limit. Specifically, SendSure:

- classifies the recipient account (owner program, executable flag,
  account layout) to tell wallets from programs, mints, and token
  accounts;
- derives the recipient's associated token account address locally
  (PDA derivation, pure Python) and checks whether it exists and is
  frozen — that's how it knows about the one-time account-creation
  deposit, whose current cost it fetches live rather than hardcoding;
- parses Token-2022 mint extensions directly from account data
  (transfer-fee config with epoch-aware schedule selection,
  non-transferable, permanent delegate, transfer hook, default
  account state, on-chain metadata name/symbol);
- builds a **Solana Pay** URL (`solana:…?amount=…&spl-token=…`) and
  renders its QR code with a from-spec, dependency-free encoder;
- parses finished transactions (including inner instructions and
  versioned transactions) into plain-language confirmations, and
  degrades gracefully to a balance-change summary for complex
  transactions like swaps.

Set `SOLANA_RPC_URL` to use your own RPC endpoint.

## Safety model

- **Read-only.** No keys, no signing, no sending, no custody. The
  worst SendSure can do is give you information.
- **It refuses to arm a dangerous send.** STOP verdicts get no
  Solana Pay link and no QR code — there is nothing to scan by
  accident.
- **Honest limits.** SendSure cannot tell whether a normal-looking
  wallet belongs to the person you think it does — always confirm
  the address with the recipient through a channel you trust. It
  does not label exchange deposit addresses (it can't verify them),
  so if you're depositing to an exchange, follow their memo/tag
  instructions. Prices are live quotes, not guarantees.

## Samples

Real captured outputs in [`samples/`](samples/) — every number from
live mainnet runs on 11 Dec 2026:

1. `01-clear-usdc-idr.txt` — clean 50 USDC send, values in IDR,
   plus `card-usdc-50.html` (the shareable card with QR).
2. `02-stop-program-address.txt` — the Jupiter program pasted as a
   recipient: STOP, no QR (`card-stop-program.html`).
3. `03-stop-wrong-token-account.txt` — BONK aimed at a USDC-only
   account: STOP, with the owner's wallet named as the fix.
4. `04-transfer-fee-preview.txt` — 1,000 ZCAT: 30 fee, 970 arrives
   (`card-fee-token.html`).
5. `05-brand-new-address.txt` — first-ever receive: gentle warning,
   value in rupiah.
6. `06-confirm-transaction.txt` — a real signature explained.

## History

Built from 1 December 2026 onwards for the Long Tail hackathon
(Consumer Apps track). Prices by CoinGecko
(https://www.coingecko.com). MIT licensed — see `LICENSE`.
