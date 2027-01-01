# AUREVAN SMM Reseller API

## Getting access
1. Apply at `https://YOUR-DOMAIN/reseller`.
2. AUREVAN approves the application and gives you an API key. The key is shown once; store it securely.
3. Deposit into your reseller wallet (below). Orders are refused without enough balance.

You set your own retail prices. Only the wholesale price shown by `services` is deducted.

## Endpoint and authentication
`POST https://YOUR-DOMAIN/api/v2` with a form body (`application/x-www-form-urlencoded`). Responses are JSON.
Every request needs `key` and `action`. Call it from your server only, never from a browser or app.

    curl -X POST https://YOUR-DOMAIN/api/v2 --data key=YOUR_KEY --data action=balance

The body is form encoded, not JSON.

## Errors
Errors return HTTP 200 (the usual SMM panel convention) with:

    {"error": "Insufficient wallet balance", "code": "insufficient_funds"}

| code | meaning |
|---|---|
| invalid_key | key missing, wrong or revoked |
| suspended | account not active |
| ip_not_allowed | your IP is not on the allowed list |
| rate_limited | too many requests; wait a minute |
| usage_limit | daily order or spending limit reached |
| insufficient_funds | deposit more before ordering |
| invalid / invalid_form | a parameter is missing or out of range |
| duplicate | `request_id` was already used with different parameters |
| not_found | unknown order, refill, service or deposit |
| not_eligible / unsupported | refill or cancel not available |
| maintenance | ordering is paused |
| unknown_action | check `action` |
| server_error | check order status before retrying |

Other codes may appear; always show your user a generic failure when you see an unknown one.

## Actions

### services
    key=K&action=services
    [{"service":1,"name":"Example","type":"Default","category":"Followers","rate":"1.500000",
      "min":"100","max":"10000","refill":true,"cancel":true,"dripfeed":false}]

`rate` is your wholesale USD price per 1000. Only type `Default` is offered at present.

### add
| parameter | required | notes |
|---|---|---|
| service | yes | ID from `services` |
| link | yes | |
| quantity | yes | per run when drip-feeding |
| runs | no | drip-feed, 2-100; only if `dripfeed` is true |
| interval | with runs | minutes between runs |
| request_id | recommended | 8-80 of `A-Za-z0-9_-`; repeating it returns the same order without a second charge |

    key=K&action=add&service=1&link=https://example.com/p/1&quantity=1000&request_id=shop-000123
    {"order": 812}

With drip-feed you are charged for `quantity x runs`.
If a request times out, repeat it **with the same request_id**. Without one, a repeat creates a new paid order.
An order ID is returned even if processing later fails; check `status`. Failed orders are refunded to your wallet.

### status / multi_status
    key=K&action=status&order=812
    {"charge":"1.500000","start_count":"3572","status":"Partial","remains":"157","currency":"USD"}

    key=K&action=multi_status&orders=812,813          (up to 100; action=status with orders= also works)
    {"812":{...},"999":{"error":"Incorrect order ID"}}

| status | meaning |
|---|---|
| Pending | accepted, not yet confirmed |
| Processing / In progress | being delivered |
| Completed | delivered |
| Partial | partly delivered; the undelivered part is refunded |
| Canceled | canceled and refunded |
| Failed | not placed; refunded |

A submission with an unknown outcome stays `Pending` until AUREVAN reconciles it. It is never resent or refunded automatically.

### refill / multi_refill
    key=K&action=refill&order=812          -> {"refill": 5}
    key=K&action=multi_refill&orders=812,813
    [{"order":812,"refill":5},{"order":813,"refill":{"error":"..."}}]

### refill_status / multi_refill_status
    key=K&action=refill_status&refill=5    -> {"status":"Completed"}
    key=K&action=multi_refill_status&refills=5,6
    [{"refill":5,"status":"Pending"},{"refill":"6","error":"Refill not found"}]

### cancel
    key=K&action=cancel&orders=812,813
    [{"order":812,"cancel":1},{"order":813,"cancel":{"error":"..."}}]

`cancel: 1` means the request was accepted. The refund is credited when the order shows Canceled or Partial.

### balance
    key=K&action=balance   -> {"balance":"90.000000","currency":"USD"}

### transactions
    key=K&action=transactions&page=1
    [{"id":9,"type":"order_payment","amount":"-2.000000","balance_after":"98.000000",
      "description":"Order #812","created_at":"..."}]

## Deposits (USDT on BNB Smart Chain, BEP20 only)
1. `key=K&action=deposit&amount=100`

       {"deposit":7,"status":"Pending","pay_amount":"100.0042","address":"0x...","asset":"USDT",
        "network":"BNB Smart Chain (BEP20)","expires_at":"..."}

2. Send **exactly** `pay_amount` USDT to `address`, after creating the request. Your exchange's withdrawal fee
   must not reduce the amount received.
3. `key=K&action=deposit_submit&deposit=7&tx_hash=0x...`
4. Poll `key=K&action=deposit_status&deposit=7` until `status` is `Confirmed` (credited), `Rejected` or `Failed`
   (see `reason`). `Verifying` means waiting for confirmations.

A wrong network, token or amount is not credited automatically; contact support.

## Self-service portal
Signed-in customers can apply, create, rotate and revoke keys (password required), set an IP whitelist, add API
funds and read their request log under **Reseller API** on the website. The same reference is at `/#api-docs`.
An administrator approves each application. An existing reseller is matched to a customer account by verified
email, or linked by an administrator.
