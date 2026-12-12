; SPI controller, mode 0, MSB first, CS_N held low for a multi-byte transfer.
; SCLK P2, MOSI P3, MISO P4, CS_N P5. 4 ticks per bit. .div 3 -> 5 MHz, .div 15 -> 1 MHz.
; Host sends N-1 (0..255), then N data bytes; N bytes come back. 16-bit words = 2 bytes.
.div 3
.side P2
.shift_out left
.shift_in left
        set pins P5, 1          side 0      ; CS_N idle high, SCLK low
        set oe P2, 1
        set oe P3, 1
        set oe P5, 1
frame:  pull                    side 0      ; byte count - 1
        mov y, osr
        set pins P5, 0                      ; assert CS_N for the whole transfer
byte:   pull                    side 0
        set x, 7                side 0
bit:    out pins P3, 1          side 0 [1]  ; SCLK low; MOSI changes
        in  pins P4, 1          side 1      ; SCLK rises; MISO sampled
        jmp x-- bit             side 1
        push                    side 0
        jmp y-- byte            side 0
        set pins P5, 1                      ; deassert CS_N
        jmp frame
