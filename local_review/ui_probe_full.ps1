param([string]$Html, [string]$Out = "$PSScriptRoot\ui_probe_full_out.html")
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
    const sel = document.querySelector('#tt-tp');
    o.tpOpts = [...sel.options].length;
    o.tpSelected = sel.options[sel.selectedIndex].textContent;
    o.rows = document.querySelectorAll('#tt-main tr[data-k]').length;
    o.firstRows = [...document.querySelectorAll('#tt-main tr[data-k]')].slice(0, 3).map(r => r.innerText.replace(/\s+/g, ' '));
    o.cdyn = [...document.querySelectorAll('#tt-main tr[data-k]')].filter(r => /CDYN/.test(r.dataset.k)).map(r => r.innerText.replace(/\s+/g, ' ')).slice(0, 6);
    o.domains = [...new Set([...document.querySelectorAll('#tt-main tr[data-k] td:first-child')].map(x => x.textContent.trim()))];
    o.heatHdr = [...document.querySelectorAll('#i-heat th')].map(x => x.textContent);
    const c = document.querySelector('#i-heat td.hc[data-col="0"]');
    if (c) { c.click(); o.afterClick = { sel: document.querySelectorAll('#tt-main tr.ttsel').length, dim: document.querySelectorAll('#tt-main tr.ttdim').length, chip: document.querySelector('#tt-hf').innerText, flagbox: document.querySelector('#i-flagbox').open }; }
    o.badges = document.querySelectorAll('#tt-main .ttfl').length;
    o.foot = document.querySelector('#tt-foot').innerText.slice(0, 160);
    o.upm = (document.body.innerText.match(/0\.95|0\.915/g) || []).length;
  } catch (e) { o.err = String(e) + ' ' + (e.stack || ''); }
  o.errs = window.__errs;
  const pre = document.createElement('pre'); pre.id = 'probe'; pre.textContent = JSON.stringify(o, null, 1); document.body.appendChild(pre);
}, 1500));
</script></body>
'@
$idx = $src.LastIndexOf('</body>')
$src = $src.Substring(0, $idx) + $probe + $src.Substring($idx + 7)
[IO.File]::WriteAllText($Out, $src, [Text.Encoding]::UTF8)
$dom = "$PSScriptRoot\dom_full.txt"
Start-Process $edge -ArgumentList '--headless=new', '--disable-gpu', '--allow-file-access-from-files', "--user-data-dir=$env:TEMP\edge_probe3", '--virtual-time-budget=40000', '--dump-dom', "file:///$($Out -replace '\\','/')" -RedirectStandardOutput $dom -RedirectStandardError "$PSScriptRoot\dom_full.err" -Wait
$txt = [IO.File]::ReadAllText($dom)
$m = [regex]::Match($txt, '<pre id="probe">(.*?)</pre>', 'Singleline')
if ($m.Success) { [Net.WebUtility]::HtmlDecode($m.Groups[1].Value) } else { "probe not found; dom length " + $txt.Length }
