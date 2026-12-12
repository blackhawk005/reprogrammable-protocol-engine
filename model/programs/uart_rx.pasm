; UART RX, 8N1, LSB first, on P1. 8 ticks per bit, sample at 1.5, 2.5, ... bits.
; Bad stop bit: byte is still pushed and FLAG is set. Full RX FIFO: byte dropped, RX_OVF.
.div 65
.shift_in right
.jmppin P1
idle:   wait 1 P1               ; line must be idle (high) first: after START the
                                ; synchronizer reads 0, and a line may start low
start:  wait 0 P1               ; tick 0: start-bit edge (checked every clock)
        set x, 7        [7]     ; ticks 1-8
        nop             [2]     ; ticks 9-11
bit:    in pins P1, 1   [6]     ; samples at ticks 12, 20, ...
        jmp x-- bit
        push nb                 ; drop + RX_OVF if the host is behind
        jmp pin start           ; stop bit high -> back to WAIT
        flag set                ; framing error (the byte was already pushed)
        jmp idle                ; wait for the line to go idle
