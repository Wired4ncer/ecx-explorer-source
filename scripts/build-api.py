#!/usr/bin/env python3
"""Patch the mempool backend for ECX's difficulty rule.

ECX since v1.1.0 (ecash-com/bitcoin src/pow.cpp, read at master c8474e0): from height 973,728 the difficulty
changes every 288 blocks (heights divisible by 288), target timespan 288 x 600 s, measured timespan clamped to
1/4..4x, and new target = old x (6T + measured) / 7T. So one adjustment moves difficulty by at most +12 % / -30 %.
Stock mempool assumes Bitcoin: 2016-block epochs, change = 600 / avg - 1 clamped to +300 / -75 %, and a 504-block
sliding window ("quarter epoch") for the first quarter of an epoch — with 288-block epochs that window would
always be used, so it is switched off.

Reads the stock files out of the backend IMAGE (pinned by digest in compose.yml), writes patched copies
that compose.yml mounts read-only over the originals:
  python3 build-api.py <image> <out-dir>
The script stops if a stock string is missing, so a new image cannot be half-patched. Restart the api
The adjustment history (mining.js $indexDifficultyAdjustments) is built from bits changes between
consecutive blocks, not from 2016, so it needs no patch: delete a wrong row from `difficulty_adjustments` and
the indexer writes it again from the chain.
"""
import subprocess, sys
from pathlib import Path

image, out = sys.argv[1], Path(sys.argv[2])
API = "/backend/package/api"

def stock(name, base=API):
    return subprocess.run(["podman", "run", "--rm", "--entrypoint", "cat", image, f"{base}/{name}"],
                          check=True, capture_output=True, text=True).stdout

def patch(name, subs, base=API):
    s = stock(name, base)
    for a, b, *n in subs:
        want = n[0] if n else 1
        if s.count(a) != want:
            sys.exit(f"{name}: stock string found {s.count(a)}x, expected {want}: {a[:80]}")
        s = s.replace(a, b)
    out.mkdir(parents=True, exist_ok=True)
    (out / name).write_text(s)
    print(f"patched {name}: {len(subs)} substitutions")

# goes out in /api/v1/init-data and the websocket's init data, so it is blanked here at the source.
patch("backend-info.js", [
    ("            osVersion: `${os_1.default.type()} ${os_1.default.release()}`,\n",
     "            osVersion: '?', // ECX: public site, do not show the kernel\n"),
])

# Same review: mempool answers every websocket message, with no limit, so a loop of {"action":"init"} (18 KB each)
# one init data per 30 s, 64 KB per message. Over the limit the message is ignored, the socket stays open.
patch("websocket-handler.js", [
    ("                    try {\n"
     "                        const parsedMessage = JSON.parse(message);\n",
     "                    try {\n"
     "                        const ecxNow = Date.now();\n"
     "                        if (message.length > 65536) {\n"
     "                            client.close();\n"
     "                            return;\n"
     "                        }\n"
     "                        client['ecxTokens'] = Math.min(20, (client['ecxTokens'] ?? 20) + (ecxNow - (client['ecxLast'] ?? ecxNow)) / 2000);\n"
     "                        client['ecxLast'] = ecxNow;\n"
     "                        if (client['ecxTokens'] < 1) {\n"
     "                            return;\n"
     "                        }\n"
     "                        client['ecxTokens'] -= 1;\n"
     "                        const parsedMessage = JSON.parse(message);\n"),
    ("                        if (parsedMessage.action === 'init') {\n",
     "                        if (parsedMessage.action === 'init' && ecxNow - (client['ecxInit'] ?? 0) >= 30000) {\n"),
    ("                            client.send(this.serializedInitData);\n",
     "                            client['ecxInit'] = ecxNow;\n"
     "                            client.send(this.serializedInitData);\n"),
])

patch("difficulty-adjustment.js", [
    ("    const EPOCH_BLOCK_LENGTH = 2016; // Bitcoin mainnet\n",
     "    const EPOCH_BLOCK_LENGTH = 288; // ECX: 288-block retarget from 973,728 (ecash v1.1.0)\n"),
    ("(blocksInEpoch === 2015 ? latestBlockTimestamp : nowSeconds)",
     "(blocksInEpoch === EPOCH_BLOCK_LENGTH - 1 ? latestBlockTimestamp : nowSeconds)"),
    # ECX: no 504-block sliding window (with 288-block epochs it would always apply)
    ("    if (quarterEpochTime && blocksInEpoch < 503) {",
     "    if (false && quarterEpochTime && blocksInEpoch < 503) { // ECX: off"),
    ("        difficultyChange = (BLOCK_SECONDS_TARGET / (actualTimespan / (blocksInEpoch + 1)) - 1) * 100;\n",
     "        // ECX: target = old * (6T + measured) / 7T, measured clamped to 1/4..4x -> +12 % / -30 % at most\n"
     "        const ecxAvg = Math.min(4 * BLOCK_SECONDS_TARGET, Math.max(BLOCK_SECONDS_TARGET / 4, actualTimespan / (blocksInEpoch + 1)));\n"
     "        difficultyChange = (7 * BLOCK_SECONDS_TARGET / (6 * BLOCK_SECONDS_TARGET + ecxAvg) - 1) * 100;\n"),
])

patch("blocks.js", [
    ("const heightDiff = blockHeightTip % 2016;", "const heightDiff = blockHeightTip % 288; // ECX"),
    ("if (blockHeightTip >= 2016) {", "if (blockHeightTip >= 288) { // ECX"),
    ("$getBlockHash(blockHeightTip - heightDiff - 2016);", "$getBlockHash(blockHeightTip - heightDiff - 288); // ECX"),
    # ECX 2026-11-01: compare a retarget block with the block BEFORE it, not with this.currentBits. Stock keeps
    # currentBits from start-up / the last retarget the live loop saw; after a restart that fast-forwarded past a
    # retarget it is one epoch stale (982,080 showed +25.3 %, real +12 %). Stock bug, rare with 2016-block epochs.
    ("if (block.height % 2016 === 0) {",
     "if (block.height % 288 === 0) { // ECX\n"
     "                const ecxPrevBits = (await bitcoin_api_factory_1.default.$getBlock(verboseBlock.previousblockhash)).bits; // ECX"),
    ("calcBitsDifference)(this.currentBits, block.bits)", "calcBitsDifference)(ecxPrevBits, block.bits)", 2),
])

# Sole-payee rule (2026-12-21, "fxha solo"). A pool entry may carry `soleAddresses`: a block whose coinbase pays
# exactly ONE address, and that address is listed there, belongs to that pool. Checked only AFTER every stock rule
# (addresses, then tags, in list order) found nothing, so a tagged block of the same miner keeps its tag's pool and a
# pool block that merely pays the address (one payee among many) is never touched. Stock code never reads the field;
# the database drops it, so it is read from the JSON list in memory (`this.miningPools`, set at every list load) and
# mapped to the database row by its unique id. Also used when a new list re-checks the Unknown blocks.
patch("pools-parser.js", [
    ("                    return pools[i];\n"
     "                }\n"
     "            }\n"
     "        }\n"
     "    }\n"
     "    /**\n"
     "     * Manually add the 'unknown pool'\n",
     "                    return pools[i];\n"
     "                }\n"
     "            }\n"
     "        }\n"
     "        // ECX: sole-payee rule, only when nothing above matched (build-api.py)\n"
     "        const ecxPayees = [...new Set(Array.isArray(addresses) ? addresses.filter((a) => typeof a === 'string' && a) : [])];\n"
     "        if (ecxPayees.length === 1) {\n"
     "            for (const jp of (Array.isArray(this.miningPools) ? this.miningPools : [])) {\n"
     "                if (Array.isArray(jp.soleAddresses) && jp.soleAddresses.indexOf(ecxPayees[0]) !== -1) {\n"
     "                    const hit = pools.find((p) => (p.uniqueId !== undefined ? p.uniqueId : p.id) === jp.id);\n"
     "                    if (hit) {\n"
     "                        return hit;\n"
     "                    }\n"
     "                }\n"
     "            }\n"
     "        }\n"
     "    }\n"
     "    /**\n"
     "     * Manually add the 'unknown pool'\n"),
])

# Sole-payee rule, start-up fix (2026-12-21 eve). Stock loads the pool JSON into memory (setMiningPools) ONLY when its
# sha changed; on any other start `miningPools` stays [] and the sole-payee rule above never fires for new blocks (seen
# live: REV 33's installer restarts the api twice, so 987,921+ stayed Unknown). So on an unchanged sha with an empty
# list: load it into memory (no DB migration: the DB already has this list), then re-check the Unknown blocks once, so
# blocks indexed while the list was missing get their name. Runs once per start, before the disk cache is loaded.
patch("pools-updater.js", [
    ("            if (this.currentSha !== null && this.currentSha === githubSha) {\n"
     "                return;\n"
     "            }\n",
     "            if (this.currentSha !== null && this.currentSha === githubSha) {\n"
     "                // ECX: memory list missing on a plain restart (build-api.py, sole-payee rule)\n"
     "                if (!(Array.isArray(pools_parser_1.default.miningPools) && pools_parser_1.default.miningPools.length)) {\n"
     "                    const ecxPools = await this.query(this.poolsUrl);\n"
     "                    if (Array.isArray(ecxPools) && ecxPools.length) {\n"
     "                        pools_parser_1.default.setMiningPools(ecxPools);\n"
     "                        logger_1.default.info(`ECX: pools-v2.json loaded into memory (${ecxPools.length} pools, sha unchanged)`, this.tag);\n"
     "                        if (config_1.default.DATABASE.ENABLED === true) {\n"
     "                            // re-check Unknown; ask for a hashrate re-index only if a block changed (review MED, 12-21)\n"
     "                            const ecxMining = require(\"../api/mining/mining\").default;\n"
     "                            const ecxFlag = ecxMining.reindexHashrateRequested;\n"
     "                            const ecxUnknown = await require(\"../repositories/PoolsRepository\").default.$getUnknownPool();\n"
     "                            const ecxCount = async () => (await database_1.default.query('SELECT COUNT(*) AS n FROM blocks WHERE pool_id = ?', [ecxUnknown.id]))[0][0].n;\n"
     "                            const ecxBefore = await ecxCount();\n"
     "                            await pools_parser_1.default.$reindexBlocksForPool(ecxUnknown.id);\n"
     "                            const ecxAfter = await ecxCount();\n"
     "                            if (ecxAfter === ecxBefore) {\n"
     "                                ecxMining.reindexHashrateRequested = ecxFlag;\n"
     "                            }\n"
     "                            logger_1.default.info(`ECX: Unknown blocks re-checked: ${ecxBefore} -> ${ecxAfter}`, this.tag);\n"
     "                        }\n"
     "                    } else {\n"
     "                        // fetch failed: retry in ~10 min like stock's catch, not in a week (review LOW, 12-21)\n"
     "                        logger_1.default.err(`ECX: could not load pools-v2.json into memory; retrying in 10 minutes`, this.tag);\n"
     "                        this.lastRun = now - Math.max(config_1.default.MEMPOOL.POOLS_UPDATE_DELAY - 600, 600);\n"
     "                    }\n"
     "                }\n"
     "                return;\n"
     "            }\n"),
], base="/backend/package/tasks")

# Address search (2026-11-25). ElectrumX caps an address's history (MAX_SEND) but its balance and coin lists read every
# coin of the address, with no cap (guard.conf also answers 404 for coin lists): one huge address could use up its memory. So ask for the history first; when that
# is refused, nothing else is asked. The scripthash routes have no such check: guard.conf answers 404 for them.
# The refusal reaches the visitor as 422 with a plain sentence (bitcoin.routes.js below), not 413: stock's 413 page links to
# mempool.space (Bitcoin).
patch("electrum-api.js", [
    ("            const balance = await this.$getScriptHashBalance(addressInfo.scriptPubKey);\n"
     "            const history = await this.$getScriptHashHistory(addressInfo.scriptPubKey);\n",
     "            const history = await this.$getScriptHashHistory(addressInfo.scriptPubKey); // ECX: capped, so first\n"
     "            const balance = await this.$ecxBalance(addressInfo.scriptPubKey);\n"),
    ("        const scripthash = this.encodeScriptHash(addressInfo.scriptPubKey);\n"
     "        return this.$getScriptHashUtxos(scripthash);\n",
     "        await this.$getScriptHashHistory(addressInfo.scriptPubKey); // ECX: capped, so first\n"
     "        const scripthash = this.encodeScriptHash(addressInfo.scriptPubKey);\n"
     "        return this.$getScriptHashUtxos(scripthash);\n"),
    # A balance reads every coin, and few transactions can hold very many: one balance at a time, at most 20 waiting.
    ("    $getScriptHashBalance(scriptHash) {\n",
     "    ecxBalanceQueue = Promise.resolve();\n"
     "    ecxBalanceWaiting = 0;\n"
     "    $ecxBalance(scriptHash) {\n"
     "        if (this.ecxBalanceWaiting >= 20) {\n"
     "            return Promise.reject(new Error('busy'));\n"
     "        }\n"
     "        this.ecxBalanceWaiting++;\n"
     "        // A lookup that never answers must not hold the queue: ElectrumX itself gives up after 30 s.\n"
     "        const run = this.ecxBalanceQueue.then(() => {\n"
     "            let timer;\n"
     "            const limit = new Promise((_, reject) => { timer = setTimeout(() => reject(new Error('timeout')), 35000); });\n"
     "            return Promise.race([this.$getScriptHashBalance(scriptHash), limit]).finally(() => clearTimeout(timer));\n"
     "        });\n"
     "        this.ecxBalanceQueue = run.catch(() => undefined).then(() => { this.ecxBalanceWaiting--; });\n"
     "        return run;\n"
     "    }\n"
     "    $getScriptHashBalance(scriptHash) {\n"),
], base=API + "/bitcoin")

patch("bitcoin.routes.js", [
    ("            if (e instanceof Error && e.message === 'Invalid Bitcoin address') {\n",
     "            if (e instanceof Error && e.message === 'history too large') {\n"
     "                res.status(422).type('text/plain').send('This address has too many transactions to show here (the limit is about 10,000).');\n"
     "                return;\n"
     "            }\n"
     "            if (e instanceof Error && e.message === 'Invalid Bitcoin address') {\n", 3),
], base=API + "/bitcoin")

# Block pages (2026-12-20). To show one block, stock asks the node for every input's previous transaction, one RPC each
# (block 987,411: 13,868), and goes on after the visitor has left. A crawler piled these up until the api ran out of
# memory (6 crashes on 2026-12-19). "getblock 3" returns the spent outputs with the block: one call. Inputs without them
# (a block whose undo data the node lacks) still take the old way. One block at a time needs up to ~200 MB, so: two at
# once, at most 30 waiting; then "busy" (500, which the edge does not cache).
patch("bitcoin-api.js", [
    ("    async $getTxsForBlock(hash, fallbackToCore = false) {\n"
     "        const verboseBlock = await this.bitcoindClient.getBlock(hash, 2);\n",
     "    ecxBlocksRunning = 0;\n"
     "    ecxBlocksWaiting = [];\n"
     "    /** @asyncUnsafe */\n"
     "    async $getTxsForBlock(hash, fallbackToCore = false) {\n"
     "        if (this.ecxBlocksRunning >= 2 && this.ecxBlocksWaiting.length >= 30) {\n"
     "            throw new Error('busy');\n"
     "        }\n"
     "        if (this.ecxBlocksRunning >= 2) {\n"
     "            await new Promise((resolve) => this.ecxBlocksWaiting.push(resolve)); // woken with the slot already taken\n"
     "        }\n"
     "        else {\n"
     "            this.ecxBlocksRunning++;\n"
     "        }\n"
     "        try {\n"
     "            return await this.$ecxTxsForBlock(hash);\n"
     "        }\n"
     "        finally {\n"
     "            const next = this.ecxBlocksWaiting.shift();\n"
     "            if (next) {\n"
     "                next();\n"
     "            }\n"
     "            else {\n"
     "                this.ecxBlocksRunning--;\n"
     "            }\n"
     "        }\n"
     "    }\n"
     "    /** @asyncUnsafe */\n"
     "    async $ecxTxsForBlock(hash) {\n"
     "        const verboseBlock = await this.bitcoindClient.getBlock(hash, 3); // ECX: with the spent outputs\n"),
    ("        esploraTransaction.vout = transaction.vout.map((vout) => {\n"
     "            return {\n",
     "        const ecxVout = (vout) => {\n"
     "            return {\n"),
    ("                scriptpubkey_type: this.translateScriptPubKeyType(vout.scriptPubKey.type),\n"
     "            };\n"
     "        });\n",
     "                scriptpubkey_type: this.translateScriptPubKeyType(vout.scriptPubKey.type),\n"
     "            };\n"
     "        };\n"
     "        esploraTransaction.vout = transaction.vout.map(ecxVout);\n"),
    ("                prevout: null,\n", "                prevout: vin.prevout ? ecxVout(vin.prevout) : null, // ECX: from getblock 3\n"),
    ("            const innerTx = await this.$getRawTransaction(transaction.vin[i].txid, false, false);\n"
     "            transaction.vin[i].prevout = innerTx.vout[transaction.vin[i].vout];\n"
     "            transaction_utils_1.default.addInnerScriptsToVin(transaction.vin[i]);\n"
     "            totalIn += innerTx.vout[transaction.vin[i].vout].value;\n",
     "            if (!transaction.vin[i].prevout) { // ECX: already there from getblock 3\n"
     "                const innerTx = await this.$getRawTransaction(transaction.vin[i].txid, false, false);\n"
     "                transaction.vin[i].prevout = innerTx.vout[transaction.vin[i].vout];\n"
     "            }\n"
     "            transaction_utils_1.default.addInnerScriptsToVin(transaction.vin[i]);\n"
     "            totalIn += transaction.vin[i].prevout.value;\n"),
], base=API + "/bitcoin")

# five exchanges for BITCOIN's price, so fiat was off (FIAT_PRICE_ENABLED=false) and the explorer showed no values.
# Now one feed: ecpool.tech's /api/pool/market via the guard's /fw-market.json (127.0.0.1:8082, same proxy the pill
# uses). It takes `ecxAvg` (the mean of wECX on Jupiter + native ECX on neoxa — what the pool site's "≈ $" lines use),
# falling back to `ecx` (wECX alone); a price older than 10 min counts as none (the site's rule). USD only.
# Also: 2 decimals instead of whole dollars (fine for Bitcoin, ~1 % off at ~$45), and no Bitcoin price history
# (MtGox/Kraken) is ever written into the prices table.
ECX_FEED = """        // ECX: one feed, ecpool.tech's market API through the local guard (build-api.py, 2026-11-03)
        this.feeds.push({
            name: 'ecpool.tech',
            currencies: ['USD'],
            $fetchPrice: async (currency) => {
                if (currency !== 'USD') {
                    return -1;
                }
                const r = await fetch('http://127.0.0.1:8082/fw-market.json', { signal: AbortSignal.timeout(10000) });
                if (!r.ok) {
                    return -1;
                }
                const d = await r.json();
                const now = Date.now() / 1000;
                const fresh = (e) => !!e && typeof e.usd === 'number' && isFinite(e.usd) && e.usd > 0 &&
                    typeof e.at === 'number' && now - e.at <= 600 && e.at <= now + 60;
                if (fresh(d && d.ecxAvg)) {
                    return d.ecxAvg.usd;
                }
                if (fresh(d && d.ecx)) {
                    return d.ecx.usd;
                }
                return -1;
            },
        });
"""
patch("price-updater.js", [
    ("        this.feeds.push(new bitflyer_api_1.default()); // Does not have historical endpoint\n"
     "        this.feeds.push(new kraken_api_1.default());\n"
     "        this.feeds.push(new coinbase_api_1.default());\n"
     "        this.feeds.push(new bitfinex_api_1.default());\n"
     "        this.feeds.push(new gemini_api_1.default());\n", ECX_FEED),
    ("    currencies = ['USD', 'EUR', 'GBP', 'CAD', 'CHF', 'AUD', 'JPY'];\n",
     "    currencies = ['USD']; // ECX: USD only (the market API has no other currency)\n"),
    ("this.setLatestPrice(currency, Math.round(getMedian(prices)));",
     "this.setLatestPrice(currency, Math.round(getMedian(prices) * 100) / 100); // ECX: cents"),
    ("    async $insertHistoricalPrices() {\n",
     "    async $insertHistoricalPrices() {\n"
     "        this.historyInserted = true; // ECX: no Bitcoin price history (MtGox/Kraken) in this explorer\n"
     "        return;\n"),
    # review MED (11-03): stock keeps the last GOOD price for ever (websocket + /api/v1/prices serve latestGoodPrices),
    # so a dead or stale feed would show an old price as live. ECX: once the last good price is > 15 min old, drop it.
    ("        if (price > 0) {\n"
     "            this.latestGoodPrices[currency] = price;\n"
     "            this.latestGoodPrices.time = Math.round(new Date().getTime() / 1000);\n"
     "        }\n",
     "        if (price > 0) {\n"
     "            this.latestGoodPrices[currency] = price;\n"
     "            this.latestGoodPrices.time = Math.round(new Date().getTime() / 1000);\n"
     "        }\n"
     "        else if (Math.round(new Date().getTime() / 1000) - this.latestGoodPrices.time > 900) {\n"
     "            this.latestGoodPrices[currency] = -1; // ECX: no stale price shown as live\n"
     "        }\n"),
], base="/backend/package/tasks")

# The hashrate + difficulty chart starts at the fork. The database also holds Bitcoin's days before it,
# at ~4,000 times ECX's hashrate, so on every range over 1 month ECX was a flat line at 0. Fork = block 973,728,
# 2026-10-29 18:59 UTC. A daily point covers the 24 h BEFORE its date: 10-30 still mixes both chains, so the first one shown is
# 10-31 00:00 UTC (1793404800). Only this answer is filtered; the stored rows and the indexer stay as they are.
patch("mining-routes.js", [
    ("            const hashrates = await HashratesRepository_1.default.$getNetworkDailyHashrate(req.params.interval);\n",
     "            const hashrates = (await HashratesRepository_1.default.$getNetworkDailyHashrate(req.params.interval))\n"
     "                .filter((row) => row.timestamp >= 1793404800); // ECX: from the first full day after the fork\n"),
    ("            const difficulty = await DifficultyAdjustmentsRepository_1.default.$getAdjustments(req.params.interval, false);\n",
     "            const difficulty = (await DifficultyAdjustmentsRepository_1.default.$getAdjustments(req.params.interval, false))\n"
     "                .filter((row) => row.height >= 973728); // ECX: from the fork block\n"),
], base="/backend/package/api/mining")
