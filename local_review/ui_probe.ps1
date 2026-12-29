param([string]$Html, [string]$Out = "$PSScriptRoot\ui_probe_out.html")
$edge = 'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'
$src = [IO.File]::ReadAllText($Html, [Text.Encoding]::UTF8)
$probe = @'
<script>
window.__errs = [];
window.addEventListener('error', e => window.__errs.push(String(e.message)));
window.addEventListener('load', () => setTimeout(() => {
  const o = {};
  try {
    document.querySelector('nav button[data-t="iss"]').click();
    o.tpOpts = [...document.querySelectorAll('#tt-tp option')].map(x => x.textContent);
    o.rows = document.querySelectorAll('#tt-main tr[data-k]').length;
    o.firstRows = [...document.querySelectorAll('#tt-main tr[data-k]')].slice(0, 4).map(r => r.innerText.replace(/\s+/g, ' '));
    o.cdyn = [...document.querySelectorAll('#tt-main tr[data-k]')].filter(r => /CDYN/.test(r.dataset.k)).map(r => r.innerText.replace(/\s+/g, ' ')).slice(0, 6);
    o.heatHdr = [...document.querySelectorAll('#i-heat th')].map(x => x.textContent);
    const c = document.querySelector('#i-heat td.hc[data-col="0"]');
    c.click();
    o.afterClick = { sel: document.querySelectorAll('#tt-main tr.ttsel').length, dim: document.querySelectorAll('#tt-main tr.ttdim').length, chip: document.querySelector('#tt-hf').innerText, flagbox: document.querySelector('#i-flagbox').open };
    const b = document.querySelector('#tt-main .ttfl');
    o.badges = document.querySelectorAll('#tt-main .ttfl').length;
    if (b) { b.click(); o.pop = document.querySelector('#tt-pop').innerText.slice(0, 300); }
    o.foot = document.querySelector('#tt-foot').innerText;
    o.sumTxt = document.querySelector('#tt-sum').innerText.slice(0, 200);
  } catch (e) { o.err = String(e) + ' ' + (e.stack || ''); }
  o.errs = window.__errs;
  const pre = document.createElement('pre'); pre.id = 'probe'; pre.textContent = JSON.stringify(o, null, 1); document.body.appendChild(pre);
}, 800));
</script></body>
'@
$idx = $src.LastIndexOf('</body>')
$src = $src.Substring(0, $idx) + $probe + $src.Substring($idx + 7)
[IO.File]::WriteAllText($Out, $src, [Text.Encoding]::UTF8)
$dom = & $edge --headless=new --user-data-dir="$env:TEMP\edge_probe" --disable-gpu --allow-file-access-from-files --virtual-time-budget=15000 --dump-dom "file:///$($Out -replace '\\','/')" 2>$null
$txt = $dom -join "`n"
$m = [regex]::Match($txt, '<pre id="probe">(.*?)</pre>', 'Singleline')
if ($m.Success) { [Net.WebUtility]::HtmlDecode($m.Groups[1].Value) } else { "probe not found; dom length " + $txt.Length }

