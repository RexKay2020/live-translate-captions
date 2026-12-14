import docx

from livesubs.documents import detect_language, translate_document


class FakeMT:
    def translate(self, text, src, tgt, fast=False):
        return f"<{tgt}>{text}"

    def _translate_batch(self, sents, src, tgt, beam):
        self.src = src
        return [f"<{tgt}>{s}" for s in sents]


def test_detect_language():
    assert detect_language("La gastronomía de Mallorca se basa en el pan, los vegetales y la carne.") == "spa_Latn"
    assert detect_language("Le chat est sur la table et il dort toute la journée.") == "fra_Latn"


def test_txt(tmp_path):
    p = tmp_path / "a.txt"
    p.write_text("Hola amigo. ¿Cómo estás?\nBien.\n\nAdiós.\n", encoding="utf-8")
    mt = FakeMT()
    out, src = translate_document(mt, str(p), "eng_Latn")
    assert src == "spa_Latn" and out.endswith("a.en.txt")
    text = open(out, encoding="utf-8").read()
    assert "<eng_Latn>Hola amigo." in text and "<eng_Latn>Adiós." in text and "\n\n" in text


def test_srt_keeps_timing(tmp_path):
    p = tmp_path / "film.srt"
    p.write_text("1\n00:00:01,000 --> 00:00:02,500\n<i>Hola</i>\namigo\n\n2\n00:00:03,000 --> 00:00:04,000\nAdiós\n",
                 encoding="utf-8")
    out, _ = translate_document(FakeMT(), str(p), "fra_Latn", src="spa_Latn")
    text = open(out, encoding="utf-8-sig").read()
    assert "00:00:01,000 --> 00:00:02,500\n<fra_Latn>Hola amigo" in text
    assert text.startswith("1\n") and "\n\n2\n00:00:03,000" in text


def test_docx_keeps_paragraphs_and_tables(tmp_path):
    d = docx.Document()
    d.add_heading("Informe anual", 1)
    para = d.add_paragraph("Primera frase. ")
    para.add_run("Segunda frase.").bold = True
    t = d.add_table(rows=1, cols=2)
    t.cell(0, 0).text = "Precio"
    t.cell(0, 1).text = "Cantidad"
    p = tmp_path / "doc.docx"
    d.save(p)
    out, _ = translate_document(FakeMT(), str(p), "eng_Latn", src="spa_Latn")
    d2 = docx.Document(out)
    assert d2.paragraphs[0].text == "<eng_Latn>Informe anual"
    assert d2.paragraphs[0].style.name.startswith("Heading")
    assert d2.paragraphs[1].text == "<eng_Latn>Primera frase. <eng_Latn>Segunda frase."
    assert d2.tables[0].cell(0, 1).text == "<eng_Latn>Cantidad"
