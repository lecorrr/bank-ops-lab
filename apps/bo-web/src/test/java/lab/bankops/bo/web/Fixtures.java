package lab.bankops.bo.web;

import static java.nio.charset.StandardCharsets.UTF_8;

import java.time.OffsetDateTime;
import lab.bankops.bo.domain.DocumentStatus;
import lab.bankops.bo.domain.Priority;
import lab.bankops.bo.store.Client;
import lab.bankops.bo.store.DocumentView;

final class Fixtures {

    static final Client CLIENT = new Client(1, "40000001", "ТОВ «Лаб Зерно»");
    static final String TOKEN = "lab-token-0123456789abcdef";
    static final String PAYER = "UA593999990000000002600100001";
    static final String PAYEE = "UA963888880000000002600900001";

    private Fixtures() {}

    static byte[] pain001(String msgId, String amount) {
        return """
                <?xml version="1.0" encoding="UTF-8"?>
                <Document xmlns="urn:iso:std:iso:20022:tech:xsd:pain.001.001.09">
                  <CstmrCdtTrfInitn>
                    <GrpHdr><MsgId>%1$s</MsgId><NbOfTxs>1</NbOfTxs><CtrlSum>%2$s</CtrlSum></GrpHdr>
                    <PmtInf>
                      <PmtMtd>TRF</PmtMtd>
                      <DbtrAcct><Id><IBAN>%3$s</IBAN></Id></DbtrAcct>
                      <CdtTrfTxInf>
                        <PmtId><EndToEndId>E2E-1</EndToEndId></PmtId>
                        <Amt><InstdAmt Ccy="UAH">%2$s</InstdAmt></Amt>
                        <Cdtr><Nm>ТОВ «Постачальник»</Nm><Id><OrgId><Othr><Id>12345678</Id></Othr></OrgId></Id></Cdtr>
                        <CdtrAcct><Id><IBAN>%4$s</IBAN></Id></CdtrAcct>
                        <RmtInf><Ustrd>Оплата за зерно</Ustrd></RmtInf>
                      </CdtTrfTxInf>
                    </PmtInf>
                  </CstmrCdtTrfInitn>
                </Document>
                """.formatted(msgId, amount, PAYER, PAYEE).getBytes(UTF_8);
    }

    static DocumentView document(long id, DocumentStatus status) {
        OffsetDateTime at = OffsetDateTime.parse("2026-12-11T10:15:30+02:00");
        return new DocumentView(id, CLIENT.id(), "E2E-1", PAYER, PAYEE, "ТОВ «Постачальник»", "12345678", 125050,
                "UAH", "Оплата за зерно", Priority.HIGH, status, null, status == DocumentStatus.SUBMITTED ? null : "rule:routine-payments",
                null, at, at);
    }
}
