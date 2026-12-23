# Read-only targeted UI Automation probe. Windows PowerShell 5.1; ASCII source.
# User-supplied labels are only used for local matching, never printed in the report.
param([string[]]$Target)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
if (-not ('TuringForeground' -as [type])) {
    Add-Type @'
using System;
using System.Runtime.InteropServices;
public static class TuringForeground {
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
}
'@
}
if (-not $Target -or $Target.Count -eq 0) {
    $Target = @((Read-Host 'Enter the name of a chat or folder with an unread badge'))
}
$Target = @($Target | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
if ($Target.Count -eq 0) { throw 'At least one target label is required.' }
function Get-Property($el, $property) {
    try {
        $v = $el.GetCurrentPropertyValue($property, $true)
        if ($v -ne [System.Windows.Automation.AutomationElement]::NotSupported -and $null -ne $v) { return [string]$v }
    } catch { }
    return ''
}
function Technical($value) {
    if ($value -match '^[A-Za-z_][A-Za-z0-9_\- ]{0,110}$') { return $value }
    return '-'
}
function Describe-Role($el) {
    try {
        $role = $el.Current.ControlType.ProgrammaticName -replace '^ControlType\.', ''
        $class = Technical $el.Current.ClassName
        return "$role($class)"
    } catch { return '?' }
}
function Properties($el) {
    $result = [ordered]@{
        Name = Get-Property $el ([System.Windows.Automation.AutomationElement]::NameProperty)
        HelpText = Get-Property $el ([System.Windows.Automation.AutomationElement]::HelpTextProperty)
        ItemStatus = Get-Property $el ([System.Windows.Automation.AutomationElement]::ItemStatusProperty)
        ItemType = Get-Property $el ([System.Windows.Automation.AutomationElement]::ItemTypeProperty)
    }
    try {
        $legacy = $null
        if ($el.TryGetCurrentPattern([System.Windows.Automation.LegacyIAccessiblePattern]::Pattern, [ref]$legacy)) {
            $result['LegacyName'] = [string]$legacy.Current.Name
            $result['LegacyDescription'] = [string]$legacy.Current.Description
            $result['LegacyValue'] = [string]$legacy.Current.Value
        }
    } catch { }
    try {
        $value = $null
        if ($el.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$value)) {
            $result['Value'] = [string]$value.Current.Value
        }
    } catch { }
    return $result
}
function Mask-Property([string]$value, [string]$label) {
    if ([string]::IsNullOrWhiteSpace($value)) { return '' }
    # Replace exact label before finding counters, redact all other words and long numbers.
    $marker = '[TARGET]'
    $found = $value.IndexOf($label, [System.StringComparison]::OrdinalIgnoreCase) -ge 0
    $rest = [regex]::Replace($value, [regex]::Escape($label), $marker, 'IgnoreCase')
    $numbers = @([regex]::Matches($rest, '(?<!\d)\d{1,3}\+?(?!\d)') | ForEach-Object {$_.Value})
    $unread = $rest -match '(?i)unread|\u043d\u0435\u043f\u0440\u043e\u0447\u0438\u0442\u0430\u043d\u043d'
    if ($found -or $numbers.Count -or $unread) {
        return ('target={0}; unread-word={1}; numbers=[{2}]; chars={3}' -f $found,$unread,($numbers -join ','),$value.Length)
    }
    return ''
}
function Report-Node($el, $label, $where) {
    try {
        $props = Properties $el
        $details = @()
        foreach ($key in $props.Keys) {
            $mask = Mask-Property ([string]$props[$key]) $label
            if ($mask) { $details += "$key $mask" }
        }
        $nameLen = ([string]$props['Name']).Length
        $role = Describe-Role $el
        $offscreen = $el.Current.IsOffscreen
        if ($details.Count) { Write-Host ('  {0}: {1} offscreen={2} | {3}' -f $where,$role,$offscreen,($details -join ' | ')) }
        else { Write-Host ('  {0}: {1} offscreen={2} | name chars={3}; no numbers' -f $where,$role,$offscreen,$nameLen) }
    } catch { Write-Host "  $where`: element unavailable" }
}
Write-Host 'Switch to the messenger window within five seconds.'
Start-Sleep -Seconds 5
$root = [System.Windows.Automation.AutomationElement]::FromHandle([TuringForeground]::GetForegroundWindow())
$process = Get-Process -Id $root.Current.ProcessId -ErrorAction SilentlyContinue
Write-Host ('Foreground process: ' + $process.ProcessName)
$condition = [System.Windows.Automation.PropertyCondition]::new([System.Windows.Automation.AutomationElement]::ControlTypeProperty,[System.Windows.Automation.ControlType]::Document)
$doc = $root.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $condition)
if ($null -eq $doc) { Write-Host 'No Document role; using foreground window.'; $doc = $root }
$all = $doc.FindAll([System.Windows.Automation.TreeScope]::Descendants,[System.Windows.Automation.Condition]::TrueCondition)
Write-Host ('Accessible nodes: ' + $all.Count)
$namesRead=0; $namesNonempty=0; $numeric=0; $nodes=@()
foreach ($el in $all) {
    try {
        $n=[string]$el.Current.Name; $namesRead++
        if ($n) {$namesNonempty++}
        if ($n -match '^\s*\d{1,5}\+?\s*$') {$numeric++}
        $nodes += [pscustomobject]@{Element=$el;Name=$n}
    } catch { }
}
Write-Host "Names read: $namesRead; nonempty: $namesNonempty; pure numbers: $numeric"
$walker = [System.Windows.Automation.TreeWalker]::RawViewWalker
for ($i=0; $i -lt $Target.Count; $i++) {
    $label = $Target[$i]
    $matches = @($nodes | Where-Object {$_.Name.IndexOf($label,[System.StringComparison]::OrdinalIgnoreCase) -ge 0})
    Write-Host "=== Target $($i+1): $($matches.Count) accessible name matches ==="
    if ($matches.Count -eq 0) {
        # Label may have been exposed only as help or status text.
        foreach ($item in $nodes) {
            $el=$item.Element
            $help=Get-Property $el ([System.Windows.Automation.AutomationElement]::HelpTextProperty)
            $status=Get-Property $el ([System.Windows.Automation.AutomationElement]::ItemStatusProperty)
            if ($help.IndexOf($label,[System.StringComparison]::OrdinalIgnoreCase) -ge 0 -or $status.IndexOf($label,[System.StringComparison]::OrdinalIgnoreCase) -ge 0) {$matches += $item}
        }
        Write-Host ('Other property matches: ' + $matches.Count)
    }
    foreach ($match in ($matches | Select-Object -First 4)) {
        $el=$match.Element
        Report-Node $el $label 'match'
        try {
            $parent=$walker.GetParent($el)
            if ($null -ne $parent) {
                Report-Node $parent $label 'parent'
                $gp=$walker.GetParent($parent)
                if ($null -ne $gp) { Report-Node $gp $label 'grandparent' }
            }
            $prev=$walker.GetPreviousSibling($el)
            if ($null -ne $prev) { Report-Node $prev $label 'previous sibling' }
            $next=$walker.GetNextSibling($el)
            if ($null -ne $next) { Report-Node $next $label 'next sibling' }
            $scope=$el
            $kids=$scope.FindAll([System.Windows.Automation.TreeScope]::Descendants,[System.Windows.Automation.Condition]::TrueCondition)
            if ($kids.Count -eq 0 -and $null -ne $parent) {
                $kids=$parent.FindAll([System.Windows.Automation.TreeScope]::Descendants,[System.Windows.Automation.Condition]::TrueCondition)
            }
            Write-Host ('  nearby descendants: ' + $kids.Count)
            for ($k=0; $k -lt [Math]::Min(18,$kids.Count); $k++) { Report-Node $kids.Item($k) $label "nearby $k" }
        } catch { Write-Host ('  traversal error: ' + $_.Exception.GetType().Name) }
    }
}
Write-Host 'Only short numeric tokens, role/class metadata and label-match flags were printed; inspect before sharing.'
