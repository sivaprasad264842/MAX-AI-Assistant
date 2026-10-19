# Example allowlisted script. Say "Hey Max, run my morning script".
# Anything in this folder (.ps1 .py .bat .cmd) can be run by name; nothing outside it can.
Start-Process "https://calendar.google.com"
Start-Process "https://mail.google.com"
Write-Output "Opened calendar and mail."
