#!/usr/bin/env python3
"""Build the patched mempool frontend tree for the ECX mainnet explorer.

Replaces the hand patch of 2026-09-18 (betanet). Reads the stock tree copied out of the
frontend image, writes a patched copy that compose.yml mounts read-only:
  - title "eCash Mainnet Explorer" in every locale's index.html AND in the JS bundle
    (the app sets document.title at runtime, so an index-only patch is overwritten);
  - main bundle renamed main.ecx-mainnet-<REV>.js and icons served from /resources/favicons-ecx/,
  - navbar wordmark: hide mempool's inline SVG, show our icon + "eCash Mainnet";
  - ECX pool list + logos under /resources/ecx/ and /resources/mining-pools/.

  python3 build-www.py <stock-dir> <out-dir> <favicons-dir> <pools-v2.json> <logos-dir> [REV]
Bump REV after any change a viewer must see at once (new bundle name = edge fetches fresh).
"""
import hashlib, json, re, shutil, sys
from pathlib import Path

stock, out, favs, pools, logos = map(Path, sys.argv[1:6])
rev = sys.argv[6] if len(sys.argv) > 6 else "1"
NAME = "eCash Mainnet"
TITLE = "eCPool Explorer"
BUNDLE = f"main.ecx-mainnet-{rev}.js"
HOST = "explorer.ecpool.tech"
PREVIEW = f"https://{HOST}/resources/favicons-ecx/android-chrome-512x512.png"
DESC = "Explorer for the eCash (ECX) mainnet: blocks, transactions, fees and mining pools."

STYLE = f"""<style id="ecx-brand">
/* ECX mainnet branding: hide mempool's inline wordmark, show our icon + name (2026-10-27) */
.navbar-brand app-svg-images.mempool-logo svg, .navbar-brand app-svg-images[name="officialMempoolSpace"] svg {{ display:none !important; }}
.navbar-brand app-svg-images.mempool-logo, .navbar-brand app-svg-images[name="officialMempoolSpace"] {{ display:inline-flex !important; align-items:center; gap:.5rem; width:auto !important; height:50px !important; }}
.navbar-brand app-svg-images.mempool-logo::before, .navbar-brand app-svg-images[name="officialMempoolSpace"]::before {{ content:""; flex:none; width:186px; height:50px; background:url(/resources/favicons-ecx/explorer-logo.png) left center/contain no-repeat; }}
/* Phones open a transaction on the tracker page, with its own header: same logo, no Bitcoin label (2026-11-06). */
.nav-header app-svg-images.mempool-logo svg {{ display:none !important; }}
.nav-header app-svg-images.mempool-logo {{ display:inline-flex !important; align-items:center; width:auto !important; height:50px !important; }}
.nav-header app-svg-images.mempool-logo::before {{ content:""; flex:none; width:186px; height:50px; background:url(/resources/favicons-ecx/explorer-logo.png) left center/contain no-repeat; }}
.nav-header .network-label {{ display:none !important; }}
</style>"""

# The source link (AGPL). Until 2026-11-25 it also said that address search was coming.
# Under 992 px (bottom menu) it moves to the top of the page and scrolls away; the tracker page has no <main>, so it is hidden there.
# From 992 px it stays a child of <body>, as before.
NOTE = """<style id="ecx-note-style">#ecx-note{position:fixed;left:12px;bottom:12px;z-index:2147482000;max-width:calc(100vw - 24px);
padding:4px 10px;border-radius:6px;background:rgba(0,0,0,.72);color:#fff;font:12px/1.4 sans-serif;pointer-events:none}
@media (max-width:991px){body>#ecx-note{display:none}main>#ecx-note{position:static;max-width:none;margin:6px 12px 0;padding:0;background:none;color:#9aa1ad;text-align:center}}</style><div id="ecx-note"><a href="https://github.com/Wired4ncer/ecx-explorer-source" style="color:#d9a066;pointer-events:auto" rel="noopener">Source code</a></div>
<script>(function(){var n=document.getElementById('ecx-note');function p(){var m=window.innerWidth<992&&document.querySelector('main');if(m){if(n.parentNode!==m)m.insertBefore(n,m.firstChild)}else if(n.parentNode!==document.body)document.body.appendChild(n)}
new MutationObserver(p).observe(document.body,{childList:true,subtree:true});window.addEventListener('resize',p);p()})();</script>"""

# ASERT difficulty panel (2026-12-21). From block 987,840 the difficulty moves after EVERY block (ASERT, 2-day
# half-life), so stock's epoch bar, "Previous" retarget, "Remaining" blocks and retarget estimate no longer describe the
# chain. The difficulty widgets' stock contents are hidden and replaced by: the tip block's difficulty, its change at the
# last block and over 24 h (tip vs the block at or before the tip time - 24 h, refused if that block is > 3 h older than the mark).
# Same-origin GETs only (/api/v1/blocks, /api/v1/mining/blocks/timestamp, /api/v1/blocks/<h>), at most once a minute.
# Halving mode (.halving) and the Next Halving item are left alone. Our nodes copy the widget's _ngcontent attribute so
# the stock styles apply. English only, like the rest of our additions.
ASERT = """<style id="ecx-asert-style">
.ecx-asert>.epoch-progress,.ecx-asert>.difficulty-stats:not(.ecx-gen),.ecx-asert>.item.ecx-hide{display:none!important}
.ecx-asert>.item.ecx-gen,.ecx-asert>.difficulty-stats.ecx-gen>.item{display:table-cell!important}
.ecx-asert>.ecx-asert-note{width:100%;text-align:center;font-size:12px;color:var(--transparent-fg);margin-top:8px}
@media (max-width:484px),(min-width:768px) and (max-width:991px){app-difficulty-mining .ecx-asert>.item:not(.ecx-gen){display:none!important}}
</style><script id="ecx-asert">(function(){
var D=null,busy=0,last=0,SEL='app-difficulty .difficulty-adjustment-container:not(.halving),app-difficulty-mining .difficulty-adjustment-container';
function j(u){return fetch(u,{credentials:'omit'}).then(function(r){if(!r.ok)throw 0;return r.json()})}
function fd(d){return (d/1e9).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2})+' G'}
function pc(x){if(x==null||!isFinite(x))return '\u2014';var r=Math.round(x*1000)/10;return (r>=0?'+':'\u2212')+Math.abs(r).toFixed(1)+' %'}
function col(x){return x==null||!isFinite(x)||Math.round(x*1000)===0?'':(x>0?'var(--green)':'var(--red)')}
function load(){if(busy||Date.now()-last<55000)return;busy=1;
j('/api/v1/blocks').then(function(b){var t=b[0],p=b[1];if(!t||!(t.difficulty>0))throw 0;
var n={h:t.height,d:t.difficulty,d1:p&&p.height===t.height-1&&p.difficulty>0?t.difficulty/p.difficulty-1:null,d24:null};
var mark=t.timestamp-86400;if(!(mark>0)){D=n;return}
return j('/api/v1/mining/blocks/timestamp/'+mark).then(function(x){
var at=Date.parse(x.timestamp)/1000;if(!(x.height>0)||!(at>=mark-10800)||!(at<=mark))throw 0;
return j('/api/v1/blocks/'+x.height).then(function(o){var a=o&&o[0];if(a&&a.height===x.height&&a.difficulty>0)n.d24=t.difficulty/a.difficulty-1})
}).catch(function(){}).then(function(){D=n})
}).catch(function(){}).then(function(){busy=0;last=Date.now();paint()})}
function el(tag,cls,ng,txt){var e=document.createElement(tag);if(cls)e.className=cls;if(ng)e.setAttribute(ng,'');if(txt!=null)e.textContent=txt;return e}
function item(ng,mining,label,value,sub,colour){var i=el('div','item ecx-gen',ng);
if(mining)i.appendChild(el('h5','card-title',ng,label));
var v=el('div','card-text'+(mining?'':' bigger'),ng,value);if(colour)v.style.color=colour;i.appendChild(v);
i.appendChild(el('div','symbol',ng,mining?sub:label));return i}
function paint(){if(!D)return;var key=D.h+'|'+D.d+'|'+D.d1+'|'+D.d24;
document.querySelectorAll(SEL).forEach(function(c){
if(c.getAttribute('data-ecx-key')===key&&c.querySelector(':scope>.ecx-gen'))return;
var ng=null;for(var k=0;k<c.attributes.length;k++)if(c.attributes[k].name.indexOf('_ngcontent')===0)ng=c.attributes[k].name;
c.querySelectorAll(':scope>.ecx-gen').forEach(function(x){x.remove()});
c.classList.add('ecx-asert');c.setAttribute('data-ecx-key',key);
var mining=!!c.closest('app-difficulty-mining'),h=D.h.toLocaleString('en-US');
if(mining){var st=[].filter.call(c.children,function(x){return x.classList.contains('item')&&!x.classList.contains('ecx-gen')});
st.slice(0,2).forEach(function(x){x.classList.add('ecx-hide')});
var f=st[0]||null;
c.insertBefore(item(ng,1,'Difficulty',fd(D.d),'block '+h),f);
c.insertBefore(item(ng,1,'Last 24 h',pc(D.d24),'adjusts every block',col(D.d24)),f);
c.title='ASERT: the difficulty adjusts after every block (2-day half-life)';
}else{var s=el('div','difficulty-stats ecx-gen',ng);
s.appendChild(item(ng,0,'Difficulty \u00b7 block '+h,fd(D.d)));
s.appendChild(item(ng,0,'Last block',pc(D.d1),null,col(D.d1)));
s.appendChild(item(ng,0,'Last 24 h',pc(D.d24),null,col(D.d24)));
c.appendChild(s);c.appendChild(el('div','ecx-asert-note ecx-gen',ng,'Adjusts after every block (ASERT, 2-day half-life)'))}})}
var q=0;new MutationObserver(function(){if(q)return;q=setTimeout(function(){q=0;paint();if(document.querySelector(SEL))load()},150)}).observe(document.documentElement,{childList:true,subtree:true});
function tick(){if(document.querySelector(SEL))load()}setInterval(tick,60000);setTimeout(tick,1500);setTimeout(tick,5000);
})();</script>"""

# The AGPL's source offer and the Mempool trademark policy's attribution, at the end of every page (2026-11-05).
SOURCE_URL = "https://github.com/Wired4ncer/ecx-explorer-source"
# Sets the chosen skin before first paint. Accepts only the five names (fw-bar.js and fw-mempool.css hold the rest).
# Also: USD is the only currency with a price (the feed is USD only, others read -1), so anyone with another one saved
# goes back to USD before the app reads it, and the HIDE style below removes the currency list.
SKIN_BOOT = """<script id="ecx-skin-boot">(function(){var k=['retro','scifi','matrix','black-rose'],v=null,q=null;
try{q=new URLSearchParams(location.search).get('skin');v=k.indexOf(q)>=0||q==='default'?q:localStorage.getItem('ecx-explorer-skin')}catch(e){}
if(k.indexOf(v)>=0)document.documentElement.setAttribute('data-ecx-skin',v);
try{var f=localStorage.getItem('fiat-preference');if(f&&f!=='USD')localStorage.setItem('fiat-preference','USD')}catch(e){}})();</script>"""
LEGAL = f"""<div id="ecx-legal" style="display:none;padding:12px 16px 72px;text-align:center;font:12px/1.5 sans-serif;color:#9aa1ad">
This site runs modified software derived from the source code for mempool.space (AGPL-3.0). It is not affiliated with or
endorsed by The Mempool Open Source Project. <a href="{SOURCE_URL}" style="color:#d9a066" rel="noopener">Source code and our changes</a>.</div>
<script>(function(){{var l=document.getElementById('ecx-legal');function p(){{var f=document.querySelector('app-global-footer footer');
if(f&&l.parentNode!==f){{f.appendChild(l);l.style.display='block'}}}}new MutationObserver(p).observe(document.body,{{childList:true,subtree:true}});p()}})();</script>"""
# Trademark policy: modified software must not carry the project's logos, and their pages are not this site's.
HIDE = """<style id="ecx-marks">#btn-about,.social-links,[class*="explore-tagline"],app-global-footer app-svg-images[name="mempoolSpace"],
select[formcontrolname="fiat"],a[href$="/about"],a[href$="/terms-of-service"],a[href$="/privacy-policy"],a[href$="/trademark-policy"],a[href$="host-my-own-instance-raspberry-pi"]{display:none !important}</style>"""
# fork watch and ecpool.tech's Drivechain status); never edit it by hand. Stock mempool colours a pie slice from a
# slug -> colour map that holds only "unknown"; every other pool took a colour by its rank, so it changed day to day.
# Every pool name that links to the pool's page is coloured by that link (a style, no code change): the list under the
COLOURS_FILE = Path(__file__).resolve().with_name("pool-colours.json")
POOL_COLOURS = json.loads(COLOURS_FILE.read_text())
if (not isinstance(POOL_COLOURS, dict) or "unknown" not in POOL_COLOURS
        or not all(isinstance(k, str) and re.fullmatch(r"[a-z0-9]+", k) and isinstance(v, str)
                   and re.fullmatch(r"#[0-9a-f]{6}", v) for k, v in POOL_COLOURS.items())):
    sys.exit(f"{COLOURS_FILE}: expected {{slug: '#rrggbb'}} with an 'unknown' entry")
COLOUR_MAP_RE = re.compile(r'(?<![\w$])([\w$]{1,3})=\{unknown:"#FDD835"\}')
COLOUR_MAP_JS = "{" + ",".join(f'"{k}":"{v}"' for k, v in POOL_COLOURS.items()) + "}"
COLOUR_STYLE = ('<style id="ecx-pool-colours">'
                + "".join(f'a[href$="/mining/pool/{k}"]{{color:{v} !important}}' for k, v in POOL_COLOURS.items())
                + "</style>")
SEARCH_PLACEHOLDER = "Search blocks, transactions, addresses"
SEARCH_RE = re.compile(r'n="[^"]*",_="([^"]*)",\[\["searchInput",""\]')
GOGGLES_RE = re.compile(r'Mempool Goggles(?:\\u2122|\u2122)?')

# Exact stock strings; the script stops if one is missing so a new image cannot be half-patched.
JS_SUBS = [
    ('this.baseTitle="mempool"', f'this.baseTitle="{TITLE}"'),
    ('this.baseTitle+" - "+(this.network?this.ucfirst(this.network):"Bitcoin")+" Explorer"', 'this.baseTitle'),
    # Link previews and the canonical address (2026-11-05, before going public).
    ('this.baseDomain="mempool.space"', f'this.baseDomain="{HOST}"'),
    ('"https://mempool.space/resources/previews/mempool-space-preview.jpg"', f'"{PREVIEW}"'),
]
JS_DESC = re.compile(r'this\.baseDescription="[^"]*"')
# Exact stock tags in each locale's index.html: (old, new). New "" removes the tag.
META_SUBS = [
    ('<meta name="description" content="Explore the full Bitcoin ecosystem with The Mempool Open Source Project®. See the real-time status of your transactions, get network info, and more."/>',
     f'<meta name="description" content="{DESC}"/>'),
    ('<meta property="og:image" content="https://mempool.space/resources/previews/mempool-space-preview.jpg"/>',
     f'<meta property="og:image" content="{PREVIEW}"/>'),
    ('<meta property="og:image:width" content="2000"/>', '<meta property="og:image:width" content="512"/>'),
    ('<meta property="og:image:height" content="1000"/>', '<meta property="og:image:height" content="512"/>'),
    ('<meta property="og:description" content="Explore the full Bitcoin ecosystem with The Mempool Open Source Project®. See the real-time status of your transactions, get network info, and more."/>',
     f'<meta property="og:description" content="{DESC}"/>'),
    ('<meta name="twitter:card" content="summary_large_image">', '<meta name="twitter:card" content="summary">'),
    ('<meta name="twitter:site" content="@mempool">', ''),
    ('<meta name="twitter:creator" content="@mempool">', ''),
    ('<meta name="twitter:title" content="The Mempool Open Source Project®">', f'<meta name="twitter:title" content="{TITLE}">'),
    ('<meta name="twitter:description" content="Explore the full Bitcoin ecosystem with The Mempool Open Source Project®. See the real-time status of your transactions, get network info, and more."/>',
     f'<meta name="twitter:description" content="{DESC}"/>'),
    ('<meta name="twitter:image" content="https://mempool.space/resources/previews/mempool-space-preview.jpg"/>',
     f'<meta name="twitter:image" content="{PREVIEW}"/>'),
    ('<meta name="twitter:domain" content="mempool.space">', f'<meta name="twitter:domain" content="{HOST}">'),
    ('<link id="canonical" rel="canonical" href="https://mempool.space">', f'<link id="canonical" rel="canonical" href="https://{HOST}">'),
]

# ECX difficulty rule (2026-10-30): 288-block epochs from 973,728 (heights divisible by 288), not Bitcoin's 2016.
# The difficulty widget's epoch grid is 9 rows x (epoch / 9) columns -> 32 columns, viewBox 32 wide. The backend's
# estimate is patched by build-api.py. The chunk and the runtime that names it get new file names (edge cache).
DAA_CHUNK = "930.741470c5fc0f39d4.js"
DAA_SUBS = [
    ("d=2016*Math.floor(this.stateService.latestBlockHeight/2016)", "d=288*Math.floor(this.stateService.latestBlockHeight/288)"),
    ("this.expectedIndex=Math.min(this.expectedHeight-this.epochStart,2016)-1", "this.expectedIndex=Math.min(this.expectedHeight-this.epochStart,288)-1"),
    ("this.currentIndex<2015&&", "this.currentIndex<287&&"),
    (',2105,"remaining",!1)', ',287,"remaining",!1)'),
    ("i.remainingBlocks>1870?", "i.remainingBlocks>267?"),
    # and keeps each one square at any width.
    ('"viewBox","0 0 224 9"', '"viewBox","0 0 72 4"'),
    ("const r=t%9,l=Math.floor(t/9),c=i%9,d=Math.floor(i/9);", "if(t>i)return[];const r=t%4,l=Math.floor(t/4),c=i%4,d=Math.floor(i/4);"),   # empty range: stock drew a negative height
    ("g.push({x:l,y:r,w:1,h:9-r,status:o,expected:s})", "g.push({x:l,y:r,w:1,h:4-r,status:o,expected:s})"),
    ("g.push({x:l+1,y:0,w:d-l-1,h:9,status:o,expected:s})", "g.push({x:l+1,y:0,w:d-l-1,h:4,status:o,expected:s})"),
]

# Empty `out` but KEEP the directory itself: the running web container bind-mounts it, and a
# deleted-and-recreated directory leaves the container serving an empty tree -> 403 on every
out.mkdir(exist_ok=True)
for child in out.iterdir():
    shutil.rmtree(child) if child.is_dir() and not child.is_symlink() else child.unlink()
shutil.copytree(stock, out, dirs_exist_ok=True)

locales = 0
for idx in sorted(out.glob("*/index.html")):
    d = idx.parent
    html = idx.read_text()
    m = re.findall(r'main\.[0-9a-f]+\.js', html)
    if len(set(m)) != 1:
        sys.exit(f"{idx}: expected one main bundle, found {set(m)}")
    old = m[0]
    js = (d / old).read_text()
    for a, b in JS_SUBS:
        if js.count(a) != 1:
            sys.exit(f"{d / old}: stock string found {js.count(a)}x, expected 1: {a}")
        js = js.replace(a, b)
    js, n = JS_DESC.subn(f'this.baseDescription="{DESC}"', js)
    if n != 1:
        sys.exit(f"{d / old}: {n} baseDescription strings")
    js, n = COLOUR_MAP_RE.subn(lambda m: m.group(1) + "=" + COLOUR_MAP_JS, js)
    if n != 1:
        sys.exit(f"{d / old}: pool colour map found {n}x, expected 1")
    (d / BUNDLE).write_text(js)
    (d / old).unlink()
    html = html.replace(old, BUNDLE)
    # ECX difficulty chunk + the runtime that maps chunk 930 to its file name
    ch = (d / DAA_CHUNK).read_text()
    for a, b in DAA_SUBS:
        if ch.count(a) != 1:
            sys.exit(f"{d / DAA_CHUNK}: stock string found {ch.count(a)}x, expected 1: {a}")
        ch = ch.replace(a, b)
    daa_id = f"ecxdaa{rev}"
    (d / f"930.{daa_id}.js").write_text(ch)
    (d / DAA_CHUNK).unlink()
    rt = re.findall(r'runtime\.[0-9a-f]+\.js', html)
    if len(set(rt)) != 1:
        sys.exit(f"{idx}: expected one runtime, found {set(rt)}")
    rjs = (d / rt[0]).read_text()
    key = '930:"' + DAA_CHUNK.split(".")[1] + '"'
    if rjs.count(key) != 1:
        sys.exit(f"{d / rt[0]}: chunk map entry found {rjs.count(key)}x: {key}")
    new_rt = f"runtime.ecx-mainnet-{rev}.js"
    (d / new_rt).write_text(rjs.replace(key, f'930:"{daa_id}"'))
    (d / rt[0]).unlink()
    html = html.replace(rt[0], new_rt)
    html, n = re.subn(r'<title>[^<]*</title>', f'<title>{TITLE}</title>', html)
    if n != 1:
        sys.exit(f"{idx}: {n} <title> tags")
    html = html.replace("/resources/favicons/", "/resources/favicons-ecx/")
    for a, b in META_SUBS:
        if html.count(a) != 1:
            sys.exit(f"{idx}: stock tag found {html.count(a)}x, expected 1: {a[:70]}")
        html = html.replace(a, b)
    html = html.replace("</head>", SKIN_BOOT + STYLE + HIDE + COLOUR_STYLE + ASERT + "</head>", 1)
    if html.count("</body>") != 1:
        sys.exit(f"{idx}: expected one </body>")
    html = html.replace("</body>", LEGAL + NOTE + "</body>")
    idx.write_text(html)
    locales += 1

# tooltips, the "BTC/block" tile, halving texts. Only the bare token: not LBTC / ViaBTC / BTC.com / BTCPay /
# BTC_LightningLike / addresses.BTC / formatBTC, not an unquoted object key (BTC:), not the RPC docs' "BTC/kB".
# (A quoted "BTC": key in the API-docs example text IS changed - display text only.)
# No code compares a value with "BTC" (checked in the stock tree), so this changes display text only.
UNIT = re.compile(r'(?<![A-Za-z0-9_.$])BTC(?![A-Za-z0-9_:]|\.com|/kB)')
units = 0
for js in sorted(out.glob("*/*.js")):
    if js.parent.name == "resources":
        continue
    s, n = UNIT.subn("ECX", js.read_text())
    if n:
        js.write_text(s)
        units += n
if not units:
    sys.exit("no BTC unit strings found - stock tree changed?")

# Trademark marks in the text people see. The project's own policy and about pages stay untouched and are not linked.
for loc in sorted(p for p in out.iterdir() if (p / "index.html").exists()):
    found_search = found_goggles = 0
    for js in loc.glob("*.js"):
        s = js.read_text()
        if "Trademark Policy and Guidelines" in s:
            continue
        s, a = SEARCH_RE.subn(lambda m: f'n="{SEARCH_PLACEHOLDER}",_="{m.group(1)}",[["searchInput",""]', s)
        s, b = GOGGLES_RE.subn("Transaction filters", s)
        if a or b:
            js.write_text(s)
        found_search += a
        found_goggles += b
    if not found_search or not found_goggles:
        sys.exit(f"{loc}: search {found_search}, goggles {found_goggles}: stock changed?")

res = out / "resources"
# Remove the project's logo files, as its trademark policy asks of modified versions.
removed = 0
for pat in ("mempool-*", "promo-video/mempool-promo.*", "previews/mempool-space-preview.*", "favicons/*"):
    for f in res.glob(pat):
        f.unlink()
        removed += 1
if not removed:
    sys.exit("no logo files found - stock tree changed?")
# Frontend switches. The image's entrypoint cannot rewrite config.js (the tree is mounted read-only),
# so they are set here. No historical price: the backend (build-api.py, 11-03) now feeds the live ECX price,
# but has no ECX price history (stock would show Bitcoin's). No accelerator button:
# it sends viewers to mempool.space's paid Bitcoin service.
cfg = res / "config.js"
c = cfg.read_text()
for a, b in [("window.__env.HISTORICAL_PRICE = true;", "window.__env.HISTORICAL_PRICE = false;"),
             ("window.__env.ACCELERATOR_BUTTON = true;", "window.__env.ACCELERATOR_BUTTON = false;")]:
    if c.count(a) != 1:
        sys.exit(f"{cfg}: stock string found {c.count(a)}x, expected 1: {a}")
    c = c.replace(a, b)
cfg.write_text(c)
shutil.copytree(favs, res / "favicons-ecx")
# The icons' app name, shown when someone installs the page as an app.
mf = res / "favicons-ecx/site.webmanifest"
m = json.loads(mf.read_text())
m["name"], m["short_name"] = TITLE, "ECX Explorer"
mf.write_text(json.dumps(m, indent=2))
for f in logos.iterdir():
    if f.suffix in (".svg", ".png"):
        shutil.copy2(f, res / "mining-pools" / f.name)

# Pool list served to the backend (MEMPOOL_POOLS_JSON_URL); tree.json carries a sha so the
# backend re-imports when the list changes.
ecx = res / "ecx"
ecx.mkdir()
data = pools.read_bytes()
json.loads(data)
(ecx / "pools-v2.json").write_bytes(data)
sha = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
(ecx / "tree.json").write_text(json.dumps(
    {"sha": sha, "tree": [{"path": "pools-v2.json", "type": "blob", "sha": sha}]}, indent=2))

print(f"patched {locales} locales, bundle {BUNDLE}, {units} BTC->ECX units, pool list sha {sha[:12]}, "
      f"{len(POOL_COLOURS)} pool colours")
