"""Independent GNU assembler/linker oracle for the bounded experimental linker."""
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest

from scripts.build_user_image import pack
from scripts.link_browser_elf import link_object, MAX_OBJECT

ROOT=Path(__file__).resolve().parents[1]
ASM="""
.section .text.helper,"ax"
.type helper,@function
helper:
  ret
.size helper,.-helper
.section .text.htmlk_user_main,"ax"
.global htmlk_user_main
.type htmlk_user_main,@function
htmlk_user_main:
  call helper
  lea message(%rip), %rsi
  ud2
.size htmlk_user_main,.-htmlk_user_main
.section .rodata.message,"a"
.p2align 4
message: .ascii "hello"
.section .note.GNU-stack,"",@progbits
"""


class BrowserElfLinkTests(unittest.TestCase):
    def assemble(self, text, directory):
        source=directory/'fixture.S'
        obj=directory/'fixture.o'
        source.write_text(text)
        subprocess.run(['gcc','-c','-m64',source,'-o',obj],check=True,timeout=10)
        return obj

    def test_independent_gnu_linker_exact_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            obj=self.assemble(ASM,p)
            entry=p/'entry.o'
            subprocess.run(['gcc','-c','-m64',ROOT/'scripts/user_program_entry.S','-o',entry],check=True,timeout=10)
            ld=p/'oracle.ld'
            ld.write_text((ROOT/'scripts/user_program.ld').read_text().replace(
                '*(.rodata .rodata.*) }','*(.rodata .rodata.*) } =0x00'))
            elf=p/'result.elf'
            raw=p/'result.bin'
            subprocess.run(['ld','-m','elf_x86_64','-nostdlib','-T',ld,'-o',elf,entry,obj],check=True,timeout=10)
            subprocess.run(['objcopy','--only-section=.text','-O','binary',elf,raw],check=True,timeout=10)
            result=link_object(obj.read_bytes())
            self.assertEqual(result,pack(raw.read_bytes()))
            self.assertIn(b'hello',result)
            self.assertEqual(result,link_object(obj.read_bytes()))

    def test_unsupported_sections_relocations_and_entry_are_denied(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            cases={
                'absolute':ASM.replace('lea message(%rip), %rsi','movabs $message, %rsi'),
                'undefined':ASM.replace('call helper','call missing'),
                'writable':ASM.replace('.rodata.message,"a"','.data.message,"aw"'),
                'oversize':ASM.replace('message: .ascii "hello"','message: .space 4096'),
                'no entry':ASM.replace('htmlk_user_main','wrong_main'),
                'outside reference':ASM.replace('message(%rip)','message+100(%rip)'),
                'uninitialized':ASM+'\n.bss\n.space 16\n',
            }
            for name,source in cases.items():
                with self.subTest(name=name),self.assertRaises(ValueError):
                    link_object(self.assemble(source,p).read_bytes())

    def test_header_and_section_corruption(self):
        with tempfile.TemporaryDirectory() as tmp:
            original=self.assemble(ASM,Path(tmp)).read_bytes()
        for offset,fmt,value in [(4,'<B',1),(5,'<B',2),(18,'<H',183),(16,'<H',2),
                                 (40,'<Q',2**64-8),(60,'<H',129),(62,'<H',65535)]:
            broken=bytearray(original)
            struct.pack_into(fmt,broken,offset,value)
            with self.subTest(offset=offset),self.assertRaises(ValueError):
                link_object(bytes(broken))
        for data in (original[:63],original[:-1],bytes(MAX_OBJECT+1)):
            with self.assertRaises(ValueError):
                link_object(data)

    def test_relocation_corruption(self):
        with tempfile.TemporaryDirectory() as tmp:
            original=self.assemble(ASM,Path(tmp)).read_bytes()
        shoff=struct.unpack_from('<Q',original,40)[0]
        shnum=struct.unpack_from('<H',original,60)[0]
        sections=[struct.unpack_from('<IIQQQQIIQQ',original,shoff+i*64) for i in range(shnum)]
        reloc=next(s for s in sections if s[1]==4)
        for offset,fmt,value in [(reloc[4],'<Q',2**64-1),
                                 (reloc[4]+8,'<Q',0xffffffff00000002),
                                 (reloc[4]+16,'<q',2**63-1)]:
            broken=bytearray(original)
            struct.pack_into(fmt,broken,offset,value)
            with self.subTest(offset=offset),self.assertRaises(ValueError):
                link_object(bytes(broken))


if __name__=='__main__':
    unittest.main()
