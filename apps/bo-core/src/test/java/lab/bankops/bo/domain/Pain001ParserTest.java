package lab.bankops.bo.domain;

import static java.nio.charset.StandardCharsets.UTF_8;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.util.ArrayList;
import java.util.List;
import lab.bankops.bo.domain.Pain001Xml.PaymentInfo;
import lab.bankops.bo.domain.Pain001Xml.Transfer;
import org.junit.jupiter.api.Test;

class Pain001ParserTest {

    private final Pain001Parser parser = new Pain001Parser();

    private PaymentBatch parse(String xml) {
        return parser.parse(xml.getBytes(UTF_8));
    }

    @Test
    void readsEveryFieldOfATransfer() {
        PaymentBatch batch = parse(Pain001Xml.single(Transfer.of("E2E-1", "1250.50")));

        assertThat(batch.msgId()).isEqualTo("MSG-1");
        assertThat(batch.orders()).hasSize(1);
        PaymentOrder order = batch.orders().get(0);
        assertThat(order.endToEndId()).isEqualTo("E2E-1");
        assertThat(order.payer().value()).isEqualTo(Pain001Xml.PAYER);
        assertThat(order.payee().value()).isEqualTo(Pain001Xml.PAYEE);
        assertThat(order.payeeName()).isEqualTo("ТОВ «Постачальник»");
        assertThat(order.payeeTaxId().value()).isEqualTo("12345678");
        assertThat(order.amount().minorUnits()).isEqualTo(125050);
        assertThat(order.purpose()).isEqualTo("Оплата за зерно згідно рахунку 17");
        assertThat(order.priority()).isEqualTo(Priority.NORM);
    }

    @Test
    void aBlockSetsThePriorityOfItsTransfersAndATransferMaySetItsOwn() {
        PaymentInfo urgent = PaymentInfo.of(Transfer.of("E2E-1", "10.00"), Transfer.of("E2E-2", "20.00").withPriority("NORM"))
                .withPriority("HIGH");
        PaymentInfo normal = PaymentInfo.of(Transfer.of("E2E-3", "30.00"), Transfer.of("E2E-4", "40.00").withPriority("HIGH"));

        PaymentBatch batch = parse(Pain001Xml.document("MSG-4", "4", "100.00", urgent, normal));

        assertThat(batch.orders()).extracting(PaymentOrder::priority)
                .containsExactly(Priority.HIGH, Priority.NORM, Priority.NORM, Priority.HIGH);
    }

    @Test
    void refusesAPriorityThatIso20022DoesNotKnowWhereItStands() {
        PaymentInfo block = PaymentInfo.of(Transfer.of("E2E-1", "1.00")).withPriority("URGENT");
        PaymentInfo transfer = PaymentInfo.of(Transfer.of("E2E-1", "1.00").withPriority("high"));

        assertThatThrownBy(() -> parse(Pain001Xml.document("MSG-5", "1", null, block)))
                .isInstanceOf(ValidationException.class)
                .hasMessage("PmtInf[1]/PmtTpInf/InstrPrty: must be HIGH or NORM");
        assertThatThrownBy(() -> parse(Pain001Xml.document("MSG-5", "1", null, transfer)))
                .isInstanceOf(ValidationException.class)
                .hasMessage("PmtInf[1]/CdtTrfTxInf[1]/PmtTpInf/InstrPrty: must be HIGH or NORM");
    }

    @Test
    void readsSeveralPaymentInformationBlocksWithTheirOwnPayers() {
        PaymentInfo first = PaymentInfo.of(Transfer.of("E2E-1", "10.00"), Transfer.of("E2E-2", "20.00"));
        PaymentInfo second = PaymentInfo.of(Transfer.of("E2E-3", "30.00")).withPayer(Pain001Xml.OTHER_PAYER);

        PaymentBatch batch = parse(Pain001Xml.document("MSG-2", "3", "60.00", first, second));

        assertThat(batch.orders()).extracting(PaymentOrder::endToEndId).containsExactly("E2E-1", "E2E-2", "E2E-3");
        assertThat(batch.payers()).extracting(Iban::value).containsExactly(Pain001Xml.PAYER, Pain001Xml.OTHER_PAYER);
        assertThat(batch.totalMinorUnits()).isEqualTo(6000);
    }

    @Test
    void acceptsASoleProprietorPayeeAndAMissingControlSum() {
        Transfer transfer = Transfer.of("E2E-1", "15.00").withPayeeId("<PrvtId><Othr><Id>1234567890</Id></Othr></PrvtId>");

        PaymentBatch batch = parse(Pain001Xml.document("MSG-3", "1", null, PaymentInfo.of(transfer)));

        assertThat(batch.orders().get(0).payeeTaxId().value()).isEqualTo("1234567890");
    }

    @Test
    void refusesAnotherMessageType() {
        String xml = Pain001Xml.single(Transfer.of("E2E-1", "1.00")).replace("pain.001.001.09", "pain.001.001.03");

        assertThatThrownBy(() -> parse(xml))
                .isInstanceOf(ValidationException.class)
                .hasMessage("Document: expected a pain.001.001.09 document");
    }

    @Test
    void refusesADtdSoExternalEntitiesCannotBeRead() {
        String xml = """
                <?xml version="1.0"?>
                <!DOCTYPE Document [<!ENTITY secret SYSTEM "file:///etc/passwd">]>
                <Document xmlns="urn:iso:std:iso:20022:tech:xsd:pain.001.001.09">&secret;</Document>
                """;

        assertThatThrownBy(() -> parse(xml))
                .isInstanceOf(ValidationException.class)
                .hasMessageContaining("well-formed XML without a DTD");
    }

    @Test
    void refusesMalformedXml() {
        assertThatThrownBy(() -> parse("<Document xmlns=\"" + Pain001Parser.NAMESPACE + "\">"))
                .isInstanceOf(ValidationException.class)
                .hasMessageContaining("well-formed XML");
    }

    @Test
    void refusesACountThatDoesNotMatchTheTransfers() {
        String xml = Pain001Xml.document("MSG-4", "2", null, PaymentInfo.of(Transfer.of("E2E-1", "1.00")));

        assertThatThrownBy(() -> parse(xml))
                .isInstanceOf(ValidationException.class)
                .hasMessage("GrpHdr/NbOfTxs: declares 2 transfers but the document holds 1");
    }

    @Test
    void refusesAControlSumThatDoesNotMatch() {
        String xml = Pain001Xml.document("MSG-5", "1", "2.00", PaymentInfo.of(Transfer.of("E2E-1", "1.00")));

        assertThatThrownBy(() -> parse(xml))
                .isInstanceOf(ValidationException.class)
                .hasMessage("GrpHdr/CtrlSum: does not match the sum of the transfers");
    }

    @Test
    void refusesOtherCurrencies() {
        String xml = Pain001Xml.single(Transfer.of("E2E-1", "1.00").withCurrency("EUR"));

        assertThatThrownBy(() -> parse(xml))
                .isInstanceOf(ValidationException.class)
                .hasMessage("PmtInf[1]/CdtTrfTxInf[1]/Amt/InstdAmt: only hryvnia (Ccy=\"UAH\") is accepted");
    }

    @Test
    void refusesOtherPaymentMethods() {
        PaymentInfo cheque = PaymentInfo.of(Transfer.of("E2E-1", "1.00")).withMethod("CHK");

        assertThatThrownBy(() -> parse(Pain001Xml.document("MSG-6", "1", null, cheque)))
                .isInstanceOf(ValidationException.class)
                .hasMessage("PmtInf[1]/PmtMtd: only credit transfers (TRF) are accepted");
    }

    @Test
    void namesThePathOfAMissingField() {
        String xml = Pain001Xml.document("MSG-7", "2", null,
                PaymentInfo.of(Transfer.of("E2E-1", "1.00"), Transfer.of("E2E-2", "1.00").withPayeeName(null)));

        assertThatThrownBy(() -> parse(xml))
                .isInstanceOf(ValidationException.class)
                .hasMessage("PmtInf[1]/CdtTrfTxInf[2]/Cdtr/Nm: is required");
    }

    @Test
    void namesThePathOfAnInvalidIban() {
        String xml = Pain001Xml.single(Transfer.of("E2E-1", "1.00").withPayeeIban("UA963888880000000002600900002"));

        assertThatThrownBy(() -> parse(xml))
                .isInstanceOf(ValidationException.class)
                .hasMessage("PmtInf[1]/CdtTrfTxInf[1]/CdtrAcct/Id/IBAN: check digits do not match the account number");
    }

    @Test
    void refusesAPayeeWithoutTaxId() {
        String xml = Pain001Xml.single(Transfer.of("E2E-1", "1.00").withPayeeId("<OrgId/>"));

        assertThatThrownBy(() -> parse(xml))
                .isInstanceOf(ValidationException.class)
                .hasMessageStartingWith("PmtInf[1]/CdtTrfTxInf[1]/Cdtr/Id: ");
    }

    @Test
    void refusesTheSameEndToEndIdTwice() {
        String xml = Pain001Xml.document("MSG-8", "2", null,
                PaymentInfo.of(Transfer.of("E2E-1", "1.00"), Transfer.of("E2E-1", "2.00")));

        assertThatThrownBy(() -> parse(xml))
                .isInstanceOf(ValidationException.class)
                .hasMessage("PmtId/EndToEndId: \"E2E-1\" appears more than once");
    }

    @Test
    void refusesMoreThanAHundredTransfers() {
        List<Transfer> transfers = new ArrayList<>();
        for (int i = 1; i <= Pain001Parser.MAX_ORDERS + 1; i++) {
            transfers.add(Transfer.of("E2E-" + i, "1.00"));
        }
        PaymentInfo info = PaymentInfo.of(transfers.toArray(Transfer[]::new));

        assertThatThrownBy(() -> parse(Pain001Xml.document("MSG-9", "100", null, info)))
                .isInstanceOf(ValidationException.class)
                .hasMessage("CdtTrfTxInf: a document holds at most 100 transfers");
        assertThatThrownBy(() -> parse(Pain001Xml.document("MSG-9", "101", null, info)))
                .isInstanceOf(ValidationException.class)
                .hasMessage("GrpHdr/NbOfTxs: a document holds at most 100 transfers");
    }

    @Test
    void refusesADocumentWithoutPaymentInformation() {
        assertThatThrownBy(() -> parse(Pain001Xml.document("MSG-10", "1", null)))
                .isInstanceOf(ValidationException.class)
                .hasMessage("PmtInf: at least one payment information block is required");
    }

    @Test
    void refusesAnOverlongMessageId() {
        String xml = Pain001Xml.document("M".repeat(36), "1", null, PaymentInfo.of(Transfer.of("E2E-1", "1.00")));

        assertThatThrownBy(() -> parse(xml))
                .isInstanceOf(ValidationException.class)
                .hasMessage("GrpHdr/MsgId: must be 1 to 35 printable characters");
    }

    @Test
    void refusesANonNumericCount() {
        String xml = Pain001Xml.document("MSG-11", "one", null, PaymentInfo.of(Transfer.of("E2E-1", "1.00")));

        assertThatThrownBy(() -> parse(xml))
                .isInstanceOf(ValidationException.class)
                .hasMessage("GrpHdr/NbOfTxs: must be a positive whole number");
    }
}
