# Read-only MAX Web accessibility probe. Windows PowerShell 5.1, no install required.
# Only candidate numbers, control roles and technical class names are printed.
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
function TechnicalClass($element) {
    if ($null -eq $element) { return '-' }
    try {
        $class = $element.Current.ClassName
        if ($class -match '^[A-Za-z_][A-Za-z0-9_\- ]{0,110}$') { return $class }
    } catch { }
    return '-'
}
function RolePath($element, $walker) {
    $parts = @()
    for ($i=0; $i -lt 4 -and $null -ne $element; $i++) {
        try {
            $role = $element.Current.ControlType.ProgrammaticName -replace '^ControlType\.', ''
            $parts += "$role($(TechnicalClass $element))"
            $element = $walker.GetParent($element)
        } catch { break }
    }
    return ($parts -join ' <- ')
}
Write-Host 'Switch to the MAX Web / installed MAX window within five seconds.'
Start-Sleep -Seconds 5
$handle = [TuringForeground]::GetForegroundWindow()
$root = [System.Windows.Automation.AutomationElement]::FromHandle($handle)
if ($null -eq $root) { throw 'No foreground accessibility window.' }
$process = Get-Process -Id $root.Current.ProcessId -ErrorAction SilentlyContinue
Write-Host ('Foreground process: ' + $process.ProcessName)
Write-Host ('Window class: ' + (TechnicalClass $root))
$condition = [System.Windows.Automation.PropertyCondition]::new([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Document)
$doc = $root.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $condition)
if ($null -eq $doc) {
    Write-Host 'No accessible web document found. Focus the MAX Web window and retry.'
    exit 2
}
$cache = [System.Windows.Automation.CacheRequest]::new()
$cache.TreeScope = [System.Windows.Automation.TreeScope]::Element
$cache.Add([System.Windows.Automation.AutomationElement]::NameProperty)
$cache.Add([System.Windows.Automation.AutomationElement]::IsOffscreenProperty)
$cache.Add([System.Windows.Automation.AutomationElement]::ControlTypeProperty)
$active = $cache.Activate()
try {
    $nodes = $doc.FindAll([System.Windows.Automation.TreeScope]::Descendants,[System.Windows.Automation.Condition]::TrueCondition)
} finally { $active.Dispose() }
Write-Host ('Accessible document nodes: ' + $nodes.Count)
$walker = [System.Windows.Automation.TreeWalker]::RawViewWalker
$results = 0
foreach ($node in $nodes) {
    try {
        $name = [string]$node.Cached.Name
        $number = $null; $kind = $null
        if ($name -match '^\s*(\d{1,5}\+?)\s*$') { $number = $Matches[1]; $kind = 'numeric' }
        elseif ($name -match '(?i)(\d{1,5})\s*(?:unread|\u043d\u0435\u043f\u0440\u043e\u0447\u0438\u0442\u0430\u043d\u043d\w*)') { $number = $Matches[1]; $kind = 'unread-label' }
        elseif ($name -match '(?i)(?:unread|\u043d\u0435\u043f\u0440\u043e\u0447\u0438\u0442\u0430\u043d\u043d\w*)\s*[:=]?\s*(\d{1,5})') { $number = $Matches[1]; $kind = 'unread-label' }
        if ($null -ne $number) {
            $results++
            if ($results -le 80) {
                $path = RolePath $node $walker
                Write-Host (('{0,6} | {1,-12} | offscreen={2} | {3}' -f $number, $kind, $node.Cached.IsOffscreen, $path))
            }
        }
    } catch { }
}
Write-Host "Candidate elements: $results (first 80 shown)"
Write-Host 'Candidate numbers are not yet a verified unread count. No chat names or message text were printed.'
