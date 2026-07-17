;  numpad.ahk  -  CTRL100 agent-console hotkey layer (AutoHotkey v2)
;
;  NumLock OFF -> the numpad becomes the agent console:
;    1-6  : jump to that session (activate Claude app + Ctrl+N) and tell the daemon
;    +/-  : approve / reject the selected session (daemon)
;    .    : jump to the session that needs you (daemon)
;    0 / 7/8/9 : reported to the daemon (reserved actions)
;  NumLock ON  -> keys type numbers normally (nothing here intercepts them).
;
;  Requires AutoHotkey v2. Auto-launched by daemon.py.

#Requires AutoHotkey v2.0
#SingleInstance Force

; let WinActivate reliably bring a window to the front from the background
; (SPI_SETFOREGROUNDLOCKTIMEOUT = 0 disables the focus-steal delay)
DllCall("SystemParametersInfo", "UInt", 0x2001, "UInt", 0, "Ptr", 0, "UInt", 0)

CLAUDE := "ahk_exe Claude.exe"

; POST a key event to the daemon (for status LEDs / approvals)
SendKey(k) {
    try {
        req := ComObject("WinHttp.WinHttpRequest.5.1")
        req.Open("POST", "http://127.0.0.1:9333/key", false)
        req.SetTimeouts(300, 300, 300, 300)
        req.SetRequestHeader("Content-Type", "application/json")
        req.Send('{"key":"' k '"}')
    }
}

; jump to session N in the app: bring Claude to front (from ANY app), then Ctrl+<number>
Jump(n) {
    if WinExist(CLAUDE) {
        if WinGetMinMax(CLAUDE) = -1             ; restore if minimized
            WinRestore(CLAUDE)
        WinActivate(CLAUDE)
        if !WinWaitActive(CLAUDE, , 1) {         ; retry once if focus-steal blocked it
            WinActivate(CLAUDE)
            WinWaitActive(CLAUDE, , 1)
        }
        Sleep 60
        Send("^" n)                              ; Ctrl+N -> sidebar session N
    }
    SendKey(n)                                   ; tell the daemon (select + mark read)
}

; bring Claude to front and toggle voice recording (Ctrl+D)
Mic() {
    if WinExist(CLAUDE) {
        if WinGetMinMax(CLAUDE) = -1
            WinRestore(CLAUDE)
        WinActivate(CLAUDE)
        if !WinWaitActive(CLAUDE, , 1) {
            WinActivate(CLAUDE)
            WinWaitActive(CLAUDE, , 1)
        }
        Sleep 60
        Send("^d")                               ; toggle recording on/off
    }
    SendKey("0")
}

; --- NumLock OFF: numpad nav-names fire only when NumLock is off ---
NumpadEnd::   Jump("1")
NumpadDown::  Jump("2")
NumpadPgDn::  Jump("3")
NumpadLeft::  Jump("4")
NumpadClear:: Jump("5")
NumpadRight:: Jump("6")
NumpadHome::  SendKey("7")
NumpadUp::    SendKey("8")
NumpadPgUp::  SendKey("9")
NumpadIns::   Mic()          ; 0 = toggle voice recording (Ctrl+D)
NumpadDel::   SendKey(".")

; NumpadEnter is deliberately NOT bound: it passes through as a normal Enter so
; you can send the message straight from the numpad (it ignores NumLock anyway).

; --- operators: intercept only while NumLock is OFF, else pass through ---
#HotIf !GetKeyState("NumLock", "T")
NumpadDiv::   SendKey("/")
NumpadMult::  SendKey("*")
NumpadSub::   SendKey("-")
NumpadAdd::   SendKey("+")
#HotIf
