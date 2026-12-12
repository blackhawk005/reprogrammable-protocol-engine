; SPI controller, mode 0, 8-bit, MSB first. SCLK P2, MOSI P3, MISO P4, CS_N P5.
; 4 ticks per bit. .div 3 -> 5 MHz, .div 15 -> 1 MHz.
; One host byte in -> one byte transferred -> one byte pushed back. CS_N per byte.
.div 3
.side P2
.shift_out left
.shift_in left
        set pins P5, 1          side 0      ; CS_N idle high, SCLK low
        set oe P2, 1
        set oe P3, 1
        set oe P5, 1
loop:   pull                    side 0
        set pins P5, 0          side 0      ; assert CS_N
        set x, 7                side 0
bit:    out pins P3, 1          side 0 [1]  ; SCLK low; MOSI changes
        in  pins P4, 1          side 1      ; SCLK rises; MISO sampled
        jmp x-- bit             side 1
        push                    side 0
        set pins P5, 1          side 0      ; deassert CS_N
        jmp loop
