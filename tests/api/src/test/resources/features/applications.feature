Feature: Loan application decisions (origination-svc)
  Story IDs map to docs/stories.md. @business = decision outcomes, @technical = contract and errors.

  Background:
    * url originationUrl
    * def base = read('applicant.json')

  @LOAN-101 @business
  Scenario: Strong applicant is approved
    Given path 'applications'
    And request base
    When method post
    Then status 201
    And match response.id == '#regex APP-[0-9A-F]{10}'
    And match response.decision.outcome == 'APPROVED'
    And match response.decision.risk_score == 5
    And match response.decision.policy_failures == []

  @LOAN-102 @business
  Scenario Outline: Policy failure <code> declines without scoring
    * set base.applicant.<field> = <value>
    Given path 'applications'
    And request base
    When method post
    Then status 201
    And match response.decision.outcome == 'DECLINED'
    And match response.decision.policy_failures contains '<code>'
    And match response.decision.risk_score == null

    Examples:
      | field        | value | code                    |
      | age          | 17    | POL-01_MIN_AGE          |
      | credit_score | 579   | POL-02_MIN_CREDIT_SCORE |
      | monthly_debt | 70000 | POL-05_MAX_DTI          |

  @LOAN-103 @business
  Scenario: Mid-risk applicant is referred to an underwriter
    * set base.applicant.credit_score = 660
    * set base.applicant.employment_status = 'SELF_EMPLOYED'
    * set base.applicant.monthly_debt = 40000
    Given path 'applications'
    And request base
    When method post
    Then status 201
    And match response.decision.outcome == 'REFERRED'
    And assert response.decision.risk_score > 40 && response.decision.risk_score <= 70

  @LOAN-104 @business
  Scenario: High risk score declines even when policy passes
    * set base.applicant.credit_score = 600
    * set base.applicant.employment_status = 'UNEMPLOYED'
    Given path 'applications'
    And request base
    When method post
    Then status 201
    And match response.decision == { outcome: 'DECLINED', risk_score: 75, dti: '#number', emi: '#number', policy_failures: [], reasons: '#[]' }

  @LOAN-105 @technical
  Scenario: Submitted application can be fetched by id
    Given path 'applications'
    And request base
    When method post
    Then status 201
    * def created = response
    Given path 'applications', created.id
    When method get
    Then status 200
    And match response == created

  @LOAN-106 @technical
  Scenario: Unknown id returns 404 and invalid payload returns 422
    Given path 'applications', 'APP-DOESNOTEXIST'
    When method get
    Then status 404
    * set base.applicant.credit_score = 50
    Given path 'applications'
    And request base
    When method post
    Then status 422
