Feature: Payments, ledger and reconciliation (payments-svc)

  Background:
    * url paymentsUrl
    * def ref = 'UTR-' + java.util.UUID.randomUUID()
    * def loanId = 'APP-' + java.util.UUID.randomUUID().toString().substring(0, 8)

  @LOAN-201 @business
  Scenario: A payment posts a balanced double entry and is idempotent by reference
    Given path 'payments'
    And request { loanId: '#(loanId)', amountMinor: 1500000, reference: '#(ref)' }
    When method post
    Then status 201
    And match response.entries[*].side == ['DEBIT', 'CREDIT']
    Given path 'payments'
    And request { loanId: '#(loanId)', amountMinor: 1500000, reference: '#(ref)' }
    When method post
    Then status 200
    Given path 'ledger'
    And param loanId = loanId
    When method get
    Then status 200
    And match response.totalRepaidMinor == 1500000
    And match response.balanced == true

  @LOAN-202 @technical
  Scenario: Reusing a reference with a different amount is a conflict
    Given path 'payments'
    And request { loanId: '#(loanId)', amountMinor: 100, reference: '#(ref)' }
    When method post
    Then status 201
    Given path 'payments'
    And request { loanId: '#(loanId)', amountMinor: 999, reference: '#(ref)' }
    When method post
    Then status 409
