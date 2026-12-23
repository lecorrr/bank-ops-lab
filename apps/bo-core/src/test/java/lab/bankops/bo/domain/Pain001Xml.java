package lab.bankops.bo.domain;

import java.util.List;
import java.util.stream.Collectors;

/** Builds pain.001.001.09 test documents; every part is valid unless a test replaces it. */
final class Pain001Xml {

    static final String PAYER = "UA593999990000000002600100001";
    static final String OTHER_PAYER = "UA323999990000000002600100002";
    static final String PAYEE = "UA963888880000000002600900001";

    record Transfer(String endToEndId, String amount, String currency, String payeeName, String payeeId,
            String payeeIban, String purpose, String priority) {

        static Transfer of(String endToEndId, String amount) {
            return new Transfer(endToEndId, amount, "UAH", "ТОВ «Постачальник»",
                    "<OrgId><Othr><Id>12345678</Id></Othr></OrgId>", PAYEE, "Оплата за зерно згідно рахунку 17", null);
        }

        Transfer withCurrency(String value) {
            return new Transfer(endToEndId, amount, value, payeeName, payeeId, payeeIban, purpose, priority);
        }

        Transfer withPayeeName(String value) {
            return new Transfer(endToEndId, amount, currency, value, payeeId, payeeIban, purpose, priority);
        }

        Transfer withPayeeId(String value) {
            return new Transfer(endToEndId, amount, currency, payeeName, value, payeeIban, purpose, priority);
        }

        Transfer withPayeeIban(String value) {
            return new Transfer(endToEndId, amount, currency, payeeName, payeeId, value, purpose, priority);
        }

        Transfer withPriority(String value) {
            return new Transfer(endToEndId, amount, currency, payeeName, payeeId, payeeIban, purpose, value);
        }

        String xml() {
            String name = payeeName == null ? "" : "<Nm>" + payeeName + "</Nm>";
            return """
                    <CdtTrfTxInf>
                      <PmtId><EndToEndId>%s</EndToEndId></PmtId>%s
                      <Amt><InstdAmt Ccy="%s">%s</InstdAmt></Amt>
                      <Cdtr>%s<Id>%s</Id></Cdtr>
                      <CdtrAcct><Id><IBAN>%s</IBAN></Id></CdtrAcct>
                      <RmtInf><Ustrd>%s</Ustrd></RmtInf>
                    </CdtTrfTxInf>
                    """.formatted(endToEndId, paymentType(priority), currency, amount, name, payeeId, payeeIban, purpose);
        }
    }

    record PaymentInfo(String method, String payerIban, String priority, List<Transfer> transfers) {

        static PaymentInfo of(Transfer... transfers) {
            return new PaymentInfo("TRF", PAYER, null, List.of(transfers));
        }

        PaymentInfo withMethod(String value) {
            return new PaymentInfo(value, payerIban, priority, transfers);
        }

        PaymentInfo withPayer(String value) {
            return new PaymentInfo(method, value, priority, transfers);
        }

        PaymentInfo withPriority(String value) {
            return new PaymentInfo(method, payerIban, value, transfers);
        }

        String xml() {
            return """
                    <PmtInf>
                      <PmtInfId>PI-1</PmtInfId>
                      <PmtMtd>%s</PmtMtd>%s
                      <ReqdExctnDt><Dt>2026-12-11</Dt></ReqdExctnDt>
                      <Dbtr><Nm>ТОВ «Лаб Зерно»</Nm></Dbtr>
                      <DbtrAcct><Id><IBAN>%s</IBAN></Id></DbtrAcct>
                      <DbtrAgt><FinInstnId><Othr><Id>399999</Id></Othr></FinInstnId></DbtrAgt>
                      %s
                    </PmtInf>
                    """.formatted(method, paymentType(priority), payerIban, transfers.stream().map(Transfer::xml).collect(Collectors.joining()));
        }
    }

    private Pain001Xml() {}

    private static String paymentType(String priority) {
        return priority == null ? "" : "<PmtTpInf><InstrPrty>" + priority + "</InstrPrty></PmtTpInf>";
    }

    static String document(String msgId, String numberOfTransfers, String controlSum, PaymentInfo... infos) {
        String sum = controlSum == null ? "" : "<CtrlSum>" + controlSum + "</CtrlSum>";
        return """
                <?xml version="1.0" encoding="UTF-8"?>
                <Document xmlns="urn:iso:std:iso:20022:tech:xsd:pain.001.001.09">
                  <CstmrCdtTrfInitn>
                    <GrpHdr>
                      <MsgId>%s</MsgId>
                      <CreDtTm>2026-12-11T09:30:00+02:00</CreDtTm>
                      <NbOfTxs>%s</NbOfTxs>
                      %s
                      <InitgPty><Nm>ТОВ «Лаб Зерно»</Nm></InitgPty>
                    </GrpHdr>
                    %s
                  </CstmrCdtTrfInitn>
                </Document>
                """.formatted(msgId, numberOfTransfers, sum,
                        List.of(infos).stream().map(PaymentInfo::xml).collect(Collectors.joining()));
    }

    static String single(Transfer transfer) {
        return document("MSG-1", "1", transfer.amount(), PaymentInfo.of(transfer));
    }
}
