Set objShell = CreateObject("WScript.Shell")
Set objHTTP = CreateObject("MSXML2.ServerXMLHTTP.6.0")

running = False
On Error Resume Next
objHTTP.Open "GET", "http://127.0.0.1:8000", False
objHTTP.Send
If Err.Number = 0 And objHTTP.Status = 200 Then
    running = True
End If
On Error Goto 0

If Not running Then
    objShell.Run "cmd /c set PATH=%USERPROFILE%\.local\bin;%PATH% && claude-code-analytics", 0, False
    WScript.Sleep 3500
End If

objShell.Run "http://127.0.0.1:8000"
