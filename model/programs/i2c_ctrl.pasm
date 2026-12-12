; I2C controller, host-sequenced. SCL P6, SDA P7, both open-drain (external pull-ups).
; .div 30 -> 0.5 us tick, about 400 kHz minus rise time. .div 120 -> about 100 kHz.
;
; The host sends one command byte per bus operation:
;   0x00        START (also a repeated START)
;   0x40        STOP
;   0x80 | a<<6 BYTE: then send one data byte. 8 bits go out MSB first and are
;               read back at the same time; the 9th bit is driven to a
;               (0 = drive ACK low, 1 = release). Two bytes come back:
;               the 8 bits seen on SDA, then the 9th bit (0 = ACK, 1 = NACK).
;   Write a byte: 0xC0, data   -> returns [data, ack]
;   Read a byte:  0x80 (ACK) or 0xC0 (NACK, last byte), 0xFF -> returns [data, ack]
; Between operations SCL is held low, except after STOP (bus idle).
.od P0, P1, P2, P3, P4, P5, P6, P7      ; every pin open-drain: OUT = 1 releases
.side P6
.shift_out left
.shift_in left
.div 30                                 ; .div 120 -> about 100 kHz
        mov pins, ~null                 ; all OUT = 1 (released) ...
        mov oe, ~null                   ; ... then enable: nothing is pulled low
cmd:    pull
        out x, 1
        jmp !x ctl
        out y, 1                        ; 9th-bit value for BYTE
byte:   pull                            ; data (0xFF to read)
        set x, 7
bit:    out pins P7, 1  side 0 [1]      ; SCL low 3 ticks (with the jmp); SDA = data bit
        wait 1 P6       side 1          ; release SCL; wait until it is seen high (stretching)
        in pins P7, 1   side 1          ; sample SDA while SCL is high
        jmp x-- bit     side 0          ; SCL low
        push                            ; data byte as seen on SDA
        mov osr, ::y                    ; 9th-bit value to OSR bit 7
        out pins P7, 1  side 0 [1]      ; SCL low; ACK/NACK or release
        wait 1 P6       side 1
        in pins P7, 1   side 1          ; sample ACK
        push            side 0          ; SCL low; ACK bit back to the host
        jmp cmd
ctl:    out x, 1
        jmp !x start
stop:   set pins P7, 0  side 0 [1]      ; SCL low, SDA low
        wait 1 P6       side 1 [2]      ; SCL high; STOP setup time
        set pins P7, 1         [2]      ; SDA rises while SCL high = STOP; bus free time
        jmp cmd
start:  set pins P7, 1  side 0 [1]      ; SCL low, release SDA
        wait 1 P6       side 1 [2]      ; SCL high; repeated-START setup time
        set pins P7, 0  side 1 [2]      ; SDA falls while SCL high = START; hold time
        jmp cmd         side 0          ; SCL low
