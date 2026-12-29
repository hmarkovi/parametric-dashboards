param([string]$Html, [string]$Out = "$PSScriptRoot\ui_probe_defaults_out.html")
$edge = 'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'
$src = [IO.File]::ReadAllText($Html, [Text.Encoding]::UTF8)
$probe = @'
<script>
window.__errs = [];
window.addEventListener('error', e => window.__errs.push(String(e.message)));
window.addEventListener('load', () => setTimeout(() => {
  const o = {};
  try {
    o.b14Checked = document.querySelector('#o-b14').checked;
    o.ticked = [...document.querySelectorAll('#tp-list input:checked')].map(b => b.parentElement.textContent.trim().slice(0, 60));
    o.tpSum = document.querySelector('#tp-sum').textContent;
    document.querySelector('nav button[data-t="iss"]').click();
    o.flagboxOpenInitially = document.querySelector('#i-flagbox').open;
    o.ttSelected = document.querySelector('#tt-tp').selectedOptions[0].textContent;
    o.rows = document.querySelectorAll('#tt-main tr[data-k]').length;
    const c = document.querySelector('#i-heat td.hc[data-col="0"]');
    if (c) { c.click(); o.flagboxOpenAfterHeatClick = document.querySelector('#i-flagbox').open; o.ttChip = document.querySelector('#tt-hf').innerText; }
    document.querySelector('#o-b14').click();
    o.b14AfterClick = SHOW_B14;
  } catch (e) { o.err = String(e) + ' ' + (e.stack || ''); }
  o.errs = window.__errs;
  const pre = document.createElement('pre'); pre.id = 'probe'; pre.textContent = JSON.stringify(o, null, 1); document.body.appendChild(pre);
}, 1500));
</script></body>
'@
$idx = $src.LastIndexOf('</body>')
$src = $src.Substring(0, $idx) + $probe + $src.Substring($idx + 7)
[IO.File]::WriteAllText($Out, $src, [Text.Encoding]::UTF8)
$dom = "$PSScriptRoot\dom_defaults.txt"
Start-Process $edge -ArgumentList '--headless=new', '--disable-gpu', '--allow-file-access-from-files', "--user-data-dir=$env:TEMP\edge_probe4", '--virtual-time-budget=40000', '--dump-dom', "file:///$($Out -replace '\\','/')" -RedirectStandardOutput $dom -RedirectStandardError "$PSScriptRoot\dom_defaults.err" -Wait
$txt = [IO.File]::ReadAllText($dom)
$m = [regex]::Match($txt, '<pre id="probe">(.*?)</pre>', 'Singleline')
if ($m.Success) { [Net.WebUtility]::HtmlDecode($m.Groups[1].Value) } else { "probe not found; dom length " + $txt.Length }
