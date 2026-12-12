; UART TX, 8N1, LSB first, on P0. 8 ticks per bit.
; .div 65 -> 60 MHz / 520 = 115,385 baud (+0.16 %). .div 781 -> 9,603 baud.
.div 65
.shift_out right
        set pins P0, 1          ; idle high before enabling the driver
        set oe   P0, 1
loop:   pull                    ; wait for a byte from the host
        set x, 7
        set pins P0, 0  [7]     ; start bit, 8 ticks
bit:    out pins P0, 1  [6]     ; data bit: 7 ticks ...
        jmp x-- bit             ; ... + 1 = 8 ticks per bit
        set pins P0, 1  [7]     ; stop bit (at least 8 ticks)
        jmp loop
