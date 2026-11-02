' Despierta a Capri (icono junto al reloj). Si ya esta despierta, abre el chat.
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
carpeta = fso.GetParentFolderName(WScript.ScriptFullName)
pythonw = carpeta & "\venv\Scripts\pythonw.exe"

If Not fso.FileExists(pythonw) Then
  MsgBox "Primero ejecuta instalar.bat", 48, "Capri"
  WScript.Quit
End If

args = ""
For Each a In WScript.Arguments
  args = args & " " & a
Next

sh.CurrentDirectory = carpeta
sh.Run """" & pythonw & """ """ & carpeta & "\capri.pyw""" & args, 0, False
