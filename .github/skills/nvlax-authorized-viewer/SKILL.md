---
name: nvlax-authorized-viewer
description: Add one already-approved individual or explicitly approved distribution list as a viewer of the NVLAX Parametric Tracking website after directory verification and owner confirmation.
---

# Add an approved NVLAX viewer

Use when the site owner asks to add a viewer and supplies the person's display name and email address. A display name is for confirmation only and is never persisted. The email address is the access identifier.

## Required approval basis

Before using the site, confirm the requester is an authorized site owner and that they explicitly state the person or group is already approved for viewer access. Do not infer approval from a name, job title, email domain, or previous conversation. If approval is missing, ask for it and stop.

## Individual flow

1. Collect exactly one person's display name and one email address. Do not accept a batch for this skill.
2. Open `https://binsplit-parametric.intel.com/access/` using the signed-in owner's Windows-authenticated browser session.
3. Confirm the page shows the new **Display name**, **Email**, and **Type** fields. If the deployed page still shows the legacy bulk textarea, stop: the typed fail-closed API change has not been deployed. Do not fall back to the bulk endpoint.
4. Enter the name, email, and **Individual** type. Review the browser confirmation naming the exact email. Confirm only when the operator's approval covers that individual.
5. The server independently checks the address against the directory. It must classify as a person. If directory lookup returns group, unknown, or an error, the request must fail closed; do not retry as a different type.
6. Report only whether the person was added or already listed. Do not print the full access list. The name is not saved.

## Distribution-list/group flow

1. Require the operator to explicitly say the address is an approved distribution list/group and that all its current/future members may access the site.
2. Confirm the page shows the new **Type** selector; otherwise stop without using the legacy bulk textarea.
3. Select **Distribution list / group**. Read the group warning and obtain a fresh explicit confirmation before submitting.
4. The server must independently classify the address as a group. If it is a person, unknown, or lookup failed, stop without granting access.
5. Report only that group access was added or already listed; never enumerate its members.

## Safety requirements

- Use only the authenticated `/access/` page. Do not call database models directly, bypass Windows authentication/CSRF, use a service credential, or add owner privileges.
- If the page/API cannot verify the selected directory type, do not add the address using a generic/bulk endpoint.
- Do not store the person's name, email list, page contents, cookies, or credentials in a report or workspace file.
- Never remove or modify existing entries as part of this workflow. Access removal is a separate, explicitly approved action.
- Verify the result by the add operation's response only; avoid retrieving/displaying the full allowed-user table.
