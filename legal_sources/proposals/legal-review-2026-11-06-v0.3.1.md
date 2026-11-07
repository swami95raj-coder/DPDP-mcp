# DPDP scanner: AI legal review memo

_2026-11-06 · claude-opus-5-5 · catalog v0.3.1_

> **Not legal advice and not a legal review.** Prepared by an AI model acting in a reviewer role, using only the stored legal text, for a qualified lawyer to check. Corrigendum G.S.R. 892(E), any 2026 amendments, case law and regulator guidance were not considered. The Act text is an unofficial copy.

**Result:** 10 stated · 14 reasonable inference · 12 debatable · 11 unsupported · 0 unverified · 0 not reviewed

## Unsupported: fix or downgrade first (11)

### CHK-001

**Claim:** Check: Privacy notice is discoverable from the site. Fix it recommends: Link a DPDP-compliant privacy notice from the footer and from every form that collects personal data (Rule 3(c): give a specific link on the website/app). Severity: high. A failure is reported as a gap.

**Reasoning:** Rule 3(c) does not require a link to the notice. It requires the notice itself to give 'the particular communication link' to the website or app through which the user can withdraw consent, exercise rights and complain, so the fix misreads its cited authority. The real duty, under s.5(1), is that a notice must accompany or precede each consent request; a footer link is good practice, not a legal requirement.

> Every request made to a Data Principal under section 6 for consent shall be accompanied or preceded by a notice given by the Data Fiduciary to the Data Principal

**Suggested change:** Reframe as 'A notice accompanies or precedes each consent request (s.5(1))' and keep high severity for that. Make the footer link advisory. Remove the incorrect Rule 3(c) citation, or restate it correctly as requiring the notice to contain the communication link.

**Question for counsel:** Where a form collects personal data on a ground other than consent, is there any obligation to link a notice from that form?

### CHK-008

**Claim:** Check: Notice mentions the right to nominate. Requirement applied: The notice mentions the right to nominate one or more individuals to exercise the Data Principal's rights. Fix it recommends: Describe the right to nominate one or more individuals to exercise rights (s.14, Rule 14(4)). Severity: low. A failure is reported as a gap.

**Reasoning:** Neither s.14 nor Rule 14(4) requires the notice to mention the right to nominate. Rule 3(c)(ii) requires means to exercise rights under the Act, not an enumeration of rights. Presenting this as a gap overstates the cited texts.

> (4) To exercise the rights of the Data Principal under the Act, she may, in accordance with the terms of service of the Data Fiduciary and such law as may be applicable, nominate one or more individuals

**Suggested change:** Make this advisory. Alternatively, fold it into CHK-004 as whether means to exercise rights (including nomination) are given, citing Rule 3(c)(ii).

**Question for counsel:** Does Rule 3(c)(ii) require the notice to give a specific means for nomination, as distinct from a general rights channel?

### CHK-009

**Claim:** Check: Notice states retention period or criteria. Requirement applied: The notice states how long personal data is retained, or the criteria used to decide, and/or when it is erased. Fix it recommends: State how long each category of data is kept, or the criteria used. Align with Rule 8 (erasure periods, 1-year log retention) where applicable. Severity: medium. A failure is reported as a gap.

**Reasoning:** Rule 8 and s.8(7) impose erasure and retention obligations, but nothing requires the notice to state retention periods or criteria. Rule 3 lists the notice contents and does not include retention. This is good practice presented as a legal gap.

> At least forty-eight hours before completion of the time period for erasure of personal data under this rule, the Data Fiduciary shall inform the Data Principal that such personal data shall be erased upon completion of such period

**Suggested change:** Make this advisory. If desired, add a separate operational check for the Rule 8(2) 48-hour pre-erasure intimation and for the Rule 8(3) one-year log retention.

**Question for counsel:** Could Rule 3(b)'s 'fair account of the details necessary' for informed consent be read to require disclosure of retention periods?

### CHK-010

**Claim:** Check: Notice discloses sharing with third parties / processors. Requirement applied: The notice discloses that personal data is shared with third parties or Data Processors, and says who or which categories of recipient. Fix it recommends: Disclose categories of recipients and processors that receive personal data. Severity: medium. A failure is reported as a gap.

**Reasoning:** Section 8 deals with Data Processor contracts and the fiduciary's responsibility, not notice content. Recipient identities must be provided on request under s.11(1)(b), not in the notice. Rule 3 does not list recipients.

**Suggested change:** Make this advisory, and note that recipient identities must be supplied on request under s.11(1)(b).

**Question for counsel:** Does Rule 3(b)'s 'fair account' standard require disclosure of recipient categories for consent to be 'informed' under s.6(1)?

### CHK-011

**Claim:** Check: Notice discloses cross-border transfers (or states data stays in India). Requirement applied: The notice states where personal data is stored or processed, and whether it is transferred outside India. Fix it recommends: State where data is stored/processed and whether it is transferred outside India. Severity: medium. A failure is reported as a gap.

**Reasoning:** Rule 15 and s.16 regulate whether data may be transferred abroad; they impose no disclosure duty in the notice. Rule 3 does not mention storage location or transfers.

> Any personal data processed by a Data Fiduciary under the Act may be transferred outside the territory of India subject to the restriction that the Data Fiduciary shall meet such requirements as the Central Government may, by general or special order, specify

**Suggested change:** Make this advisory. Any legal check here should test transfers against s.16 notifications and Rule 15 orders, not notice wording.

**Question for counsel:** Are there sectoral laws preserved by s.16(2) that would apply to this client and require localisation or disclosure?

### CHK-012

**Claim:** Check: Notice addresses children's personal data (under 18). Requirement applied: The notice addresses the personal data of children (under 18): verifiable consent of a parent or guardian, and no tracking, behavioural monitoring or targeted advertising directed at children. Fix it recommends: State your policy on children's data, including verifiable parental consent (Rule 10) and the ban on tracking/targeted ads (s.9(3)). Severity: medium. A failure is reported as a gap.

**Reasoning:** Section 9 and Rule 10 impose substantive obligations (verifiable parental consent, and no tracking or targeted ads), not a duty to address children in the notice. The check also ignores the s.9(4) exemptions and lawful guardians of persons with disability. A notice that is silent on children is not itself a breach.

> A Data Fiduciary shall not undertake tracking or behavioural monitoring of children or targeted advertising directed at children.

**Suggested change:** Make the notice statement advisory. If the service is likely to process children's data, test the actual age-gating and parental-consent flows for compliance with s.9 and Rule 10.

**Question for counsel:** Does the client fall within any class or purpose exempted under s.9(4) or a notification under s.9(5)?

### CHK-020

**Claim:** Check: Baseline security headers (HSTS, X-Content-Type-Options, frame protection). Fix it recommends: Set Strict-Transport-Security, X-Content-Type-Options and CSP frame-ancestors / X-Frame-Options. Severity: low. A failure is reported as a gap.

**Reasoning:** Section 8(5) sets only a general standard of 'reasonable security safeguards' and names no particular technical controls. Specific HTTP headers such as HSTS, X-Content-Type-Options and frame protection are good security practice. Their absence cannot be called a breach on this text.

> by taking reasonable security safeguards to prevent personal data breach

**Suggested change:** Make this advisory (security hardening recommendation) rather than a reported legal gap.

### CHK-021

**Claim:** Check: Advertising / behavioural-tracking tags absent (children's data risk). Fix it recommends: If the service may be used by under-18s, remove ad/behavioural trackers or gate them behind verified age checks. Severity: medium. A failure is reported as a gap.

**Reasoning:** Section 9(3) prohibits tracking, behavioural monitoring or targeted advertising of 'children'. It does not prohibit ad tags on services generally. Flagging any site with such tags as a gap, with no evidence of processing children's data, overstates the provision, and s.9(4) and 9(5) allow exemptions. Gating by age may be a reasonable mitigation, but the age threshold depends on the definition of 'child', which is not provided.

> A Data Fiduciary shall not undertake tracking or behavioural monitoring of children or targeted advertising directed at children.

**Suggested change:** Make this advisory unless there are indications the service is directed at or used by children. Report a gap only where tracking or targeted ads are applied to children's data. Note the possible exemptions under s.9(4) and 9(5).

**Question for counsel:** What level of knowledge or likelihood of child users triggers s.9(3) for a general-audience site? Do any prescribed exemptions under s.9(4) apply to this client?

### CHK-024

**Claim:** Check: The reject choice is remembered after a reload (opt-in test). Fix it recommends: Store the user's choice (cookie/local storage) so the banner does not reappear or re-prompt on every visit. Severity: medium. A failure is reported as a gap.

**Reasoning:** Nothing in s.6 requires a refusal to be remembered or forbids prompting again. Arguing that repeated prompts make consent less than 'free' relies on guidance, not this text. Remembering the choice is good user-experience and consent-management practice.

> The consent given by the Data Principal shall be free, specific, informed, unconditional and unambiguous with a clear affirmative action

**Suggested change:** Make this advisory. Only escalate to a gap if failing to remember the rejection actually causes trackers to fire without consent, which CHK-023 already covers.

### A14

**Claim:** A notice should state retention periods or criteria, although neither s.5 nor Rule 3 lists retention among the notice contents.

**Affects:** CHK-009

**Reasoning:** Neither s.5(1) nor Rule 3 lists retention periods among the notice contents. Rule 8(2) imposes a separate pre-erasure intimation, not a notice-content duty. Rule 3(b)'s 'fair account ... at the minimum' language could be argued to extend further, but presenting retention disclosure as a legal requirement overstates the text.

> give, in clear and plain language, a fair account of the details necessary to enable the Data Principal to give specific and informed consent for the processing of her personal data, which shall include, at the minimum,

**Suggested change:** Make retention disclosure an advisory good-practice item, not a legal gap. If retained as a finding, label it as an argument based on Rule 3(b)'s 'fair account' wording, not an express requirement.

**Question for counsel:** Does Rule 3(b)'s 'fair account of the details necessary ... for specific and informed consent' require disclosure of retention periods beyond the listed minimum items?

### A15

**Claim:** A notice should disclose recipients and cross-border transfers, although neither s.5 nor Rule 3 lists them among the notice contents.

**Affects:** CHK-010, CHK-011

**Reasoning:** Section 5(1) and Rule 3 do not list recipients or cross-border transfers among the notice contents. Section 16 and Rule 15 govern transfer restrictions, not notice. Rule 3(b)'s 'at the minimum' wording leaves room for argument, but treating such disclosure as a legal requirement goes beyond the text.

> (i) an itemised description of such personal data; and (ii) the specified purpose or purposes of, and specific description of the goods or services to be provided or uses to be enabled by, such processing;

**Suggested change:** Make disclosure of recipients and cross-border transfers advisory good practice. Separately, flag any transfer to a jurisdiction notified under s.16(1), or any transfer subject to Rule 15 orders, as a distinct transfer-compliance question.

**Question for counsel:** Can Rule 3(b)'s 'fair account' requirement be read to oblige disclosure of recipients or overseas transfers where these are material to informed consent?

## Debatable: needs a lawyer's view (12)

### CHK-013

**Claim:** Check: Notice or site offered in Indian languages (Eighth Schedule) or English. Fix it recommends: Offer the notice in English and in the Eighth Schedule languages your users speak. Severity: medium. A failure is reported as a gap.

**Reasoning:** Section 5(3) requires that the Data Principal be given the 'option to access' the notice 'in English or any language specified in the Eighth Schedule'. It is unclear whether this means a choice across all Eighth Schedule languages or whether English alone can satisfy it. The fix's test of 'languages your users speak' is not in the text, and an English-only notice would pass the check as worded, so the check and the fix are inconsistent.

> The Data Fiduciary shall give the Data Principal the option to access the contents of the notice referred to in sub-sections (1) and (2) in English or any language specified in the Eighth Schedule to the Constitution.

**Suggested change:** Make the check and fix consistent with s.5(3) and s.6(3). Test whether the Data Principal is offered an option to access the notice in English or an Eighth Schedule language. Drop the 'languages your users speak' standard or present it as advisory, and limit the check to notices that accompany consent requests.

**Question for counsel:** Does 'option to access ... in English or any language specified in the Eighth Schedule' require the Data Fiduciary to make the notice available in every Eighth Schedule language on request, or is English (or a single scheduled language) sufficient?

### CHK-014

**Claim:** Check: No non-essential trackers or cookies fire before consent. Fix it recommends: Block analytics/advertising tags and cookies until the user opts in. Severity: high. A failure is reported as a gap.

**Reasoning:** The Act does not mention cookies or trackers. Section 4(1) only requires consent or a legitimate use for processing personal data. Whether tracker identifiers are personal data, and whether some analytics fall within legitimate uses (s.7, not provided), cannot be settled from this text. The 'non-essential' category is not an Act concept.

> A person may process the personal data of a Data Principal only in accordance with the provisions of this Act and for a lawful purpose,— (a) for which the Data Principal has given her consent; or (b) for certain legitimate uses.

**Suggested change:** Reframe the check as: 'trackers that process personal data fire before any consent signal'. Lower the severity to medium, and note that the result depends on the data being personal data and on no legitimate use applying. Remove 'non-essential' as a legal test.

**Question for counsel:** Do cookie identifiers, IP addresses and device data collected by analytics/advertising tags constitute personal data under the Act, and could any such processing fall within a legitimate use under s.7 so that prior consent is not required?

### CHK-015

**Claim:** Check: Consent banner offers an equally accessible reject / manage option. Fix it recommends: Add a 'Reject all' / 'Manage preferences' control as prominent as 'Accept'. Severity: high. A failure is reported as a gap.

**Reasoning:** Section 6(1) requires consent to be 'free' and 'unambiguous with a clear affirmative action'. It says nothing about a reject button or equal prominence. The comparable-ease standard in s.6(4) applies to withdrawal, not refusal. An argument from 'free' is possible, but equal prominence is a design standard drawn from guidance, not from the text.

> The consent given by the Data Principal shall be free, specific, informed, unconditional and unambiguous with a clear affirmative action

**Suggested change:** Report this as advisory or best practice rather than a legal gap. If retained, describe the risk as possible failure of 'free' consent, and lower the severity to low or medium.

**Question for counsel:** Does the absence of an equally prominent reject/manage option on a consent banner render consent not 'free' or not 'unambiguous' under s.6(1), absent specific guidance or rules on consent interface design?

### CHK-018

**Claim:** Check: Forms collecting personal data link the notice / capture consent. Fix it recommends: Show or link the privacy notice and add an unticked consent control at each collection point. Severity: high. A failure is reported as a gap.

**Reasoning:** Section 5(1) and Rule 3 do require a notice to accompany or precede every consent request. However, the check assumes every form collection relies on consent, when s.4(1)(b) allows legitimate uses. Nothing requires a separate unticked consent control, since submitting a form after a notice may itself be a 'clear affirmative action'.

> Every request made to a Data Principal under section 6 for consent shall be accompanied or preceded by a notice given by the Data Fiduciary to the Data Principal

**Suggested change:** Split the item. (1) Where a form seeks consent, a Rule 3-compliant notice must accompany or precede it: this is a gap. (2) A separate unticked consent checkbox is advisory only. State that forms processed under a legitimate use may not require a consent request.

**Question for counsel:** For typical web forms (contact, signup, newsletter), is the processing consent-based or can it rely on a legitimate use under s.7? Where consent-based, can submitting the form after a notice constitute the clear affirmative action without a separate checkbox?

### CHK-031

**Claim:** Check: Rights and grievance contact is linked directly from the homepage. Fix it recommends: Rules 9 and 14: prominently publish the DPO/grievance contact and the means to make rights requests, for example with a direct footer link. Severity: medium. A failure is reported as a gap.

**Reasoning:** Rules 9 and 14(1) require that the contact and rights-request means be 'prominently publish[ed] on its website or app'. 'Prominently' is undefined, and nothing requires a direct homepage or footer link, so a missing homepage link is a proxy test rather than a legal breach. A DPO contact is needed only 'if applicable', and publication in the app alone may satisfy the Rules.

> Every Data Fiduciary shall prominently publish on its website or app, and mention in every response to a communication for the exercise of the rights of a Data Principal under the Act, the business contact information of the Data Protection Officer, if applicable, or a person who is able to answer

**Suggested change:** Test whether the contact and rights-request means are published and reasonably prominent. Report the absence of a direct homepage/footer link as advisory or 'needs review' rather than a medium gap. Report a gap only where the information cannot be found on the website at all, after allowing for app publication.

**Question for counsel:** What placement satisfies 'prominently publish' under Rules 9 and 14 – is a link from a privacy policy sufficient, or is homepage-level visibility needed?

### CHK-032

**Claim:** Check: No unencrypted requests, and forms are not submitted over plain HTTP. Fix it recommends: Rule 6(1)(a): load every resource over HTTPS and submit every form over HTTPS. Severity: medium. A failure is reported as a gap.

**Reasoning:** Rule 6(1)(a) requires 'appropriate' security measures and gives encryption only as one example ('such as'). Submitting personal data through forms over plain HTTP is very likely inadequate, and that much is a reasonable inference. Requiring every resource (images, scripts, other requests carrying no personal data) to load over HTTPS goes beyond the text and is good practice, not a legal requirement.

> (a) appropriate data security measures, such as securing of personal data through encryption, obfuscation, masking or the use of virtual tokens mapped to that personal data;

**Suggested change:** Split the check. Forms or requests transmitting personal data (including cookies or identifiers) over plain HTTP should be a gap under Rule 6(1)(a). Other unencrypted resource loads should be advisory good practice.

**Question for counsel:** Is transmission of personal data over unencrypted HTTP per se a failure to take 'appropriate data security measures' under Rule 6(1)(a), given encryption is listed only as an example?

### A05

**Claim:** A website's general privacy policy is the 'notice' under s.5 and Rule 3, so it can be assessed against every item in Rule 3.

**Affects:** CHK-002, CHK-003, CHK-004, CHK-005, CHK-006, CHK-025, CHK-026, CHK-027

**Reasoning:** Section 5(1) ties the notice to 'every request ... for consent' and requires it to accompany or precede that request. Rule 3(a) requires the notice to be 'presented and be understandable independently'. A general privacy policy may or may not be the notice actually presented with a given consent request, so treating it as the s.5 notice by default assumes facts the scanner cannot see.

> Every request made to a Data Principal under section 6 for consent shall be accompanied or preceded by a notice given by the Data Fiduciary to the Data Principal

**Suggested change:** Assess the privacy policy against Rule 3 only as a candidate notice. State in the report that compliance depends on whether that document is actually presented with, or before, each consent request, and that an itemised notice tied to each request may be needed.

**Question for counsel:** Can a single site-wide privacy policy serve as the s.5/Rule 3 notice for every consent request on the site, given Rule 3(b)'s requirement of an itemised description and specified purposes for 'such processing'?

### A06

**Claim:** A privacy link elsewhere on the page (for example in the footer) is enough for a form to count as referencing the notice, although it is weaker than a notice at the point of collection.

**Affects:** CHK-018

**Reasoning:** The Act requires the notice to 'accompany or precede' the consent request, and Rule 3(a) requires it to be 'presented'. Neither text recognises a mere link elsewhere on the page as 'referencing' the notice. Whether a footer link counts as presenting a notice that precedes the request is not answered by the text.

> (a) be presented and be understandable independently of any other information that has been, is or may be made available by such Data Fiduciary

**Suggested change:** Do not treat a footer link as satisfying the notice requirement for a form. Flag it as an unresolved risk, and give a pass only where the notice or a direct link appears at the point of collection, before submission.

**Question for counsel:** Does a site-wide footer privacy link satisfy s.5(1)'s 'accompanied or preceded by' and Rule 3(a)'s 'presented' requirements for a specific data-collection form?

### A08

**Claim:** An English-only notice satisfies s.5(3) as long as the Data Principal has no other language need; Eighth Schedule language options are additional.

**Affects:** CHK-013

**Reasoning:** Section 5(3) requires giving 'the option to access' the notice 'in English or any language specified in the Eighth Schedule'. The word 'option' suggests a choice of languages, which an English-only notice does not offer. The text contains no exception keyed to the individual's 'language need', so the assumption's condition has no textual basis, although some may read 'English or' as allowing English alone.

> (3) The Data Fiduciary shall give the Data Principal the option to access the contents of the notice referred to in sub-sections (1) and (2) in English or any language specified in the Eighth Schedule to the Constitution.

**Suggested change:** Remove the 'no other language need' condition. Flag English-only notices, and English-only consent requests under s.6(3), as a risk that requires counsel review rather than treating them as compliant.

**Question for counsel:** Does s.5(3) (and s.6(3)) require a Data Fiduciary to offer the notice in Eighth Schedule languages, or does making it available in English alone satisfy 'English or any language specified in the Eighth Schedule'?

### A09

**Claim:** A 'Grievance Officer' with an email address satisfies the Rule 9 duty to publish business contact information.

**Affects:** CHK-007, CHK-031

**Reasoning:** Rule 9 requires business contact information of the DPO, if applicable, or of 'a person who is able to answer ... questions ... about the processing'. A title of 'Grievance Officer' neither satisfies nor fails this test; what matters is whether that person can answer processing questions, and whether a DPO is 'applicable'. Rule 9 also requires prominent publication and mention in every rights response, which an email address alone does not show.

> the business contact information of the Data Protection Officer, if applicable, or a person who is able to answer on behalf of the Data Fiduciary the questions of the Data Principal about the processing of her personal data

**Suggested change:** Treat a published Grievance Officer email as partial evidence only. Note that the person must be able to answer processing questions, that a DPO may be required where applicable, and that prominence and inclusion in rights responses cannot be verified by scan.

**Question for counsel:** Is an email address alone sufficient 'business contact information' under Rule 9, and does a contact designated only for grievances qualify as a person able to answer processing questions?

### A11

**Claim:** The s.9(3) ban on tracking and targeted advertising creates a risk for any site under-18s can reach, even if it is not directed at children.

**Affects:** CHK-012, CHK-021

**Reasoning:** Section 9(3) prohibits 'tracking or behavioural monitoring of children' without limiting it to child-directed services, so a general-audience site could be exposed. However, 'targeted advertising directed at children' is narrower. The text does not say whether a fiduciary breaches s.9(3) where it does not know a user is a child, and Rule 12 exemptions may apply.

> (3) A Data Fiduciary shall not undertake tracking or behavioural monitoring of children or targeted advertising directed at children.

**Suggested change:** Frame this as an advisory risk for general-audience sites, separate from a finding. Distinguish tracking or behavioural monitoring, which is not limited by audience, from targeted advertising, which is limited to advertising 'directed at children'. Note possible Rule 12 / Fourth Schedule exemptions.

**Question for counsel:** Is a Data Fiduciary running a general-audience site in breach of s.9(3) if it tracks users without knowing that some are children, and what age-assurance steps, if any, does the law expect?

### A13

**Claim:** The Act applies to a website scanned from India because it offers services to individuals in India, including where the organisation is based abroad.

**Affects:** CHK-001

**Reasoning:** Section 3(b) extends the Act to processing outside India only where it is 'in connection with any activity related to offering of goods or services to Data Principals within the territory of India'. A site being reachable from, or scanned from, India does not establish that it offers goods or services to people in India. Whether accessibility alone amounts to 'offering' is not answered by the text.

> (b) also apply to processing of digital personal data outside the territory of India, if such processing is in connection with any activity related to offering of goods or services to Data Principals within the territory of India;

**Suggested change:** Do not infer applicability from scan location. Require indicators that the site targets India, such as INR pricing, Indian delivery, Indian languages or a .in domain, or record applicability as an unconfirmed assumption for foreign-based organisations.

**Question for counsel:** For a foreign-based organisation, what facts establish 'offering of goods or services to Data Principals within the territory of India' under s.3(b), and does mere accessibility suffice?

## Severity to reconsider

- **CHK-001:** Reframe as 'A notice accompanies or precedes each consent request (s.5(1))' and keep high severity for that. Make the footer link advisory. Remove the incorrect Rule 3(c) citation, or restate it correctly as requiring the notice to contain the communication link.
- **CHK-006:** Raise severity to high so it is consistent with the other mandatory Rule 3 elements.
- **CHK-008:** Make this advisory. Alternatively, fold it into CHK-004 as whether means to exercise rights (including nomination) are given, citing Rule 3(c)(ii).
- **CHK-009:** Make this advisory. If desired, add a separate operational check for the Rule 8(2) 48-hour pre-erasure intimation and for the Rule 8(3) one-year log retention.
- **CHK-010:** Make this advisory, and note that recipient identities must be supplied on request under s.11(1)(b).
- **CHK-011:** Make this advisory. Any legal check here should test transfers against s.16 notifications and Rule 15 orders, not notice wording.
- **CHK-012:** Make the notice statement advisory. If the service is likely to process children's data, test the actual age-gating and parental-consent flows for compliance with s.9 and Rule 10.
- **CHK-014:** Reframe the check as: 'trackers that process personal data fire before any consent signal'. Lower the severity to medium, and note that the result depends on the data being personal data and on no legitimate use applying. Remove 'non-essential' as a legal test.
- **CHK-015:** Report this as advisory or best practice rather than a legal gap. If retained, describe the risk as possible failure of 'free' consent, and lower the severity to low or medium.
- **CHK-020:** Make this advisory (security hardening recommendation) rather than a reported legal gap.
- **CHK-021:** Make this advisory unless there are indications the service is directed at or used by children. Report a gap only where tracking or targeted ads are applied to children's data. Note the possible exemptions under s.9(4) and 9(5).
- **CHK-024:** Make this advisory. Only escalate to a gap if failing to remember the rejection actually causes trackers to fire without consent, which CHK-023 already covers.
- **CHK-031:** Test whether the contact and rights-request means are published and reasonably prominent. Report the absence of a direct homepage/footer link as advisory or 'needs review' rather than a medium gap. Report a gap only where the information cannot be found on the website at all, after allowing for app publication.
- **CHK-032:** Split the check. Forms or requests transmitting personal data (including cookies or identifiers) over plain HTTP should be a gap under Rule 6(1)(a). Other unencrypted resource loads should be advisory good practice.

## Supported by the text (spot-check)

| Item | Classification | Quote |
|---|---|---|
| CHK-002 | stated | (i) an itemised description of such personal data |
| CHK-003 | stated | (ii) the specified purpose or purposes of, and specific description of the goods or services to be provided or uses to be enabled by, such processing |
| CHK-004 | reasonable_inference | give, the particular communication link for accessing the website or app, or both, of such Data Fiduciary, and a description of other means, if any, u |
| CHK-005 | stated | (i) withdraw her consent, with the ease of doing so being comparable to that with which such consent was given |
| CHK-006 | stated | (iii) the manner in which the Data Principal may make a complaint to the Board, in such manner and as may be prescribed. |
| CHK-007 | stated | Every Data Fiduciary shall prominently publish on its website or app, and mention in every response to a communication for the exercise of the rights  |
| CHK-016 | reasonable_inference | such Data Principal shall have the right to withdraw her consent at any time, with the ease of doing so being comparable to the ease with which such c |
| CHK-017 | reasonable_inference | The consent given by the Data Principal shall be free, specific, informed, unconditional and unambiguous with a clear affirmative action |
| CHK-019 | reasonable_inference | by taking reasonable security safeguards to prevent personal data breach |
| CHK-023 | reasonable_inference | A person may process the personal data of a Data Principal only in accordance with the provisions of this Act and for a lawful purpose,— (a) for which |
| CHK-022 | reasonable_inference | Every Data Fiduciary and Consent Manager shall prominently publish on its website or app, or both, as the case may be, within a reasonable period not  |
| CHK-025 | stated | (a) be presented and be understandable independently of any other information that has been, is or may be made available by such Data Fiduciary; |
| CHK-026 | stated | give, in clear and plain language, a fair account of the details necessary to enable the Data Principal to give specific and informed consent for the  |
| CHK-027 | stated | give, the particular communication link for accessing the website or app, or both, of such Data Fiduciary, and a description of other means, if any, u |
| CHK-028 | stated | (b) the particulars, if any, such as the username or other identifier of such a Data Principal, which may be required to identify her under its terms  |
| CHK-029 | reasonable_inference | A Data Principal shall have the right to have readily available means of grievance redressal provided by a Data Fiduciary or Consent Manager |
| CHK-030 | stated | A Data Fiduciary, while obtaining verifiable consent from an individual identifying herself as the lawful guardian of a person with disability, shall  |
| A01 | reasonable_inference | “personal data” means any data about an individual who is identifiable by or in relation to such data; |
| A02 | reasonable_inference | A person may process the personal data of a Data Principal only in accordance with the provisions of this Act and for a lawful purpose,— (a) for which |
| A03 | reasonable_inference | The consent given by the Data Principal shall be free, specific, informed, unconditional and unambiguous with a clear affirmative action |
| A04 | reasonable_inference | Every request for consent under the provisions of this Act or the rules made thereunder shall be presented to the Data Principal in a clear and plain  |
| A07 | reasonable_inference | Every request made to a Data Principal under section 6 for consent shall be accompanied or preceded by a notice given by the Data Fiduciary to the Dat |
| A10 | reasonable_inference | shall prominently publish on its website or app, or both, as the case may be, within a reasonable period not exceeding ninety days under its grievance |
| A12 | reasonable_inference | (a) appropriate data security measures, such as securing of personal data through encryption, obfuscation, masking or the use of virtual tokens mapped |
