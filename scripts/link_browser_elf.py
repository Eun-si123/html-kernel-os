#!/usr/bin/env python3
"""Experimental bounded ELF64/x86-64 object -> HKEX linker, no native tools.

Only one compiler-produced ET_REL object, internal PC32/PLT32 references,
and a single read-only code page. Not an ELF loader, sandbox or HTML proof.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
import struct

if __package__:
    from .build_user_image import MAX_CODE_BYTES, pack
else:
    from build_user_image import MAX_CODE_BYTES, pack

MAX_OBJECT = 128 * 1024
MAX_SECTIONS = 128
MAX_SYMBOLS = 1024
MAX_RELOCS = 1024


@dataclass(frozen=True)
class Section:
    name: str
    kind: int
    flags: int
    address: int
    offset: int
    size: int
    link: int
    info: int
    align: int
    entsize: int


def link_object(data: bytes) -> bytes:
    """Link an internal-only object, failing closed on unsupported structure."""
    def need(condition, message):
        if not condition:
            raise ValueError(message)

    def region(offset, size):
        need(0 <= offset <= len(data) and 0 <= size <= len(data)-offset,
             'ELF range outside object')
        return data[offset:offset+size]

    def string(table, offset):
        need(0 <= offset < len(table), 'invalid ELF string offset')
        end = table.find(b'\0', offset)
        need(end >= 0, 'unterminated ELF string')
        try:
            return table[offset:end].decode('ascii')
        except UnicodeDecodeError as exc:
            raise ValueError('non-ASCII ELF name') from exc

    need(64 <= len(data) <= MAX_OBJECT, 'ELF object size')
    need(data[:16] == b'\x7fELF\x02\x01\x01'+bytes(9), 'expected little-endian ELF64 System V')
    kind, machine, version, entry, phoff, shoff, flags, ehsize, phsize, phnum, shsize, shnum, shstr = struct.unpack_from('<HHIQQQIHHHHHH',data,16)
    need((kind,machine,version,entry,phoff,flags,ehsize,phsize,phnum,shsize)==(1,62,1,0,0,0,64,0,0,64),
         'expected x86-64 relocatable object without segments')
    need(1 < shnum <= MAX_SECTIONS and 0 < shstr < shnum and shoff >= 64 and shoff%8==0, 'invalid ELF section table')
    raw = list(struct.iter_unpack('<IIQQQQIIQQ',region(shoff,shnum*64)))
    need(not any(raw[0]), 'invalid null section')
    need(raw[shstr][1]==3 and raw[shstr][2]==0, 'invalid section-name table')
    names = region(raw[shstr][4],raw[shstr][5])
    sections = [Section(string(names,r[0]),*r[1:]) for r in raw]
    ranges = [(0,64),(shoff,shoff+shnum*64)]
    for s in sections[1:]:
        need(s.address==0 and (s.align==0 or (s.align<=4096 and s.align&(s.align-1)==0)), 'invalid section address/alignment')
        if s.kind != 8:
            region(s.offset,s.size)
            if s.size:
                ranges.append((s.offset,s.offset+s.size))
        else:
            need(s.size==0, 'nonempty NOBITS unsupported')
    ranges.sort()
    need(all(a[1]<=b[0] for a,b in zip(ranges,ranges[1:])), 'overlapping ELF regions')

    code = bytearray(b'\xe8\0\0\0\0\x0f\x0b')  # same call/UD2 entry as user_program_entry.S
    locations = {}
    # Link code first, then literal read-only data; no writable sections.
    for wanted in (6,2):
        for i,s in enumerate(sections):
            if not s.flags&2 or s.flags!=wanted:
                continue
            if wanted==6:
                need(s.kind==1 and (s.name=='.text' or s.name.startswith('.text.')) and s.name!='.text.entry', 'unsupported executable section')
            else:
                need(s.kind==1 and (s.name=='.rodata' or s.name.startswith('.rodata.')), 'unsupported readonly section')
            alignment=max(s.align,1)
            offset=(len(code)+alignment-1)&-alignment
            need(offset+s.size<=MAX_CODE_BYTES, 'HKEX code exceeds one page')
            code.extend(bytes(offset-len(code)))
            if s.size:
                locations[i]=offset
                code.extend(region(s.offset,s.size))
    for i,s in enumerate(sections):
        if s.flags&2 and i not in locations:
            need(s.size==0 and ((s.flags==6 and s.kind==1 and s.name=='.text') or
                 (s.flags==3 and s.name in ('.data','.bss') and s.kind in (1,8))),
                 'unsupported allocated section')
        if not s.flags&2:
            need(s.kind in (0,1,2,3,4,0x6fff4c03), 'unsupported metadata section type')
            need(not (s.flags&~(0x80000000|0x10|0x20|0x40)), 'unsupported metadata flags')

    tables=[(i,s) for i,s in enumerate(sections) if s.kind==2]
    need(len(tables)==1, 'expected one ELF symbol table')
    symindex,table=tables[0]
    need(table.entsize==24 and table.size%24==0 and 0<table.size//24<=MAX_SYMBOLS, 'invalid ELF symbol table size')
    need(0<table.link<shnum and sections[table.link].kind==3, 'invalid symbol string table')
    strings=region(sections[table.link].offset,sections[table.link].size)
    syms=list(struct.iter_unpack('<IBBHQQ',region(table.offset,table.size)))
    need(not any(syms[0]), 'invalid null symbol')
    main=[]
    for i,(name,info,other,sec,value,size) in enumerate(syms):
        label=string(strings,name)
        if i==0:
            continue
        need(sec!=0, 'undefined symbol: '+label)
        if sec==0xfff1:  # FILE metadata, never a relocation target
            need(info==4 and value==0 and size==0, 'unsupported absolute symbol')
            continue
        need(info>>4 in (0,1) and info&15 in (0,1,2,3) and other==0, 'unsupported symbol attributes')
        need(sec in locations and value<=sections[sec].size and size<=sections[sec].size-value,
             'symbol outside linked section: '+label)
        if label=='htmlk_user_main':
            need(info==0x12 and other==0 and sections[sec].flags==6 and value<sections[sec].size and size>0,
                 'invalid entry symbol')
            main.append(locations[sec]+value)
    need(len(main)==1,'expected one htmlk_user_main')
    struct.pack_into('<i',code,1,main[0]-5)
    patched=set()
    count=0
    for s in sections:
        if s.kind!=4:
            continue
        need(s.link==symindex and s.info in locations and sections[s.info].flags==6 and s.entsize==24 and s.size%24==0,
             'unsupported relocation section')
        count+=s.size//24
        need(count<=MAX_RELOCS, 'relocation count exceeds bound')
        for offset,info,addend in struct.iter_unpack('<QQq',region(s.offset,s.size)):
            sym,kind=info>>32,info&0xffffffff
            need(kind in (2,4) and 0<sym<len(syms), 'unsupported relocation type or symbol')
            need(offset+4<=sections[s.info].size, 'relocation outside target section')
            _,_,_,sec,value,_=syms[sym]
            need(sec in locations and value<sections[sec].size, 'relocation to unsupported symbol')
            need(kind!=4 or sections[sec].flags==6, 'PLT32 target must be executable')
            pos=locations[s.info]+offset
            need(not any(x in patched for x in range(pos,pos+4)), 'overlapping relocations')
            patched.update(range(pos,pos+4))
            target=locations[sec]+value
            # Bound the common disp32-relative addend (P+4). This is not
            # instruction decoding or verification of arbitrary native code.
            need(locations[sec]<=target+addend+4<locations[sec]+sections[sec].size,
                 'relocation escapes referenced section')
            displacement=target+addend-pos
            need(-(1<<31)<=displacement<(1<<31), 'relocation overflow')
            struct.pack_into('<i',code,pos,displacement)
    return pack(bytes(code))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--object',required=True,type=Path)
    parser.add_argument('--out',required=True,type=Path)
    args=parser.parse_args()
    try:
        if args.object.is_symlink() or not args.object.is_file() or args.object.stat().st_size>MAX_OBJECT:
            raise ValueError('expected bounded regular object')
        if args.out.is_symlink() or (args.out.exists() and not args.out.is_file()):
            raise ValueError('expected regular output')
        image=link_object(args.object.read_bytes())
        args.out.write_bytes(image)
    except (OSError,ValueError) as exc:
        parser.error(str(exc))
    print('EXPERIMENTAL_HKEX_BYTES='+str(len(image)))


if __name__=='__main__':
    main()
