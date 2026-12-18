import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { apiRequest, apiFetch, API_BASE_URL } from "../../services/api";
import AdminContactCard from "../../components/AdminContactCard";
import "./Register.css";

export default function Register() {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const [proof, setProof] = useState(null);
  const [identityDocument, setIdentityDocument] = useState(null);
  const [locations, setLocations] = useState([]);
  const [form, setForm] = useState({ account_type: ["coordinator", "ngo"].includes(params.get("type")) ? params.get("type") : "volunteer", authority_type: "", designation_office: "", jurisdiction_text: "", organization_name: "", registration_reason: "", full_name: "", email: "", phone: "", address: "", location_id: "", skills: "", availability: "available", password: "", confirmPassword: "" });
  const [acceptedTerms, setAcceptedTerms] = useState(false);
  const [showPassword, setShowPassword] = useState(false);
  const [showConfirmPassword, setShowConfirmPassword] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => { apiRequest("/public/locations").then((r) => setLocations(r.data || [])).catch(() => setLocations([])); }, []);
  const needsApproval = form.account_type !== "volunteer";
  function change(e) { setForm((old) => ({ ...old, [e.target.name]: e.target.value })); }

  async function submit(e) {
    e.preventDefault(); setError(""); setSuccess("");
    if (form.password.length < 8) return setError("Password must contain at least 8 characters.");
    if (form.password !== form.confirmPassword) return setError("Passwords do not match.");
    if (!acceptedTerms) return setError("Please accept the terms and conditions.");
    if (!needsApproval && !/^[6-9]\d{9}$/.test(form.phone.trim())) return setError("Enter a valid 10-digit Indian mobile number.");
    if (needsApproval) {
      if (!form.authority_type.trim()) return setError("Say who you are applying as.");
      if (form.account_type === "ngo" && !form.organization_name.trim()) return setError("Organisation name is required for an NGO application.");
      if (!form.jurisdiction_text.trim() || !form.registration_reason.trim()) return setError("The area you will manage and the reason are required.");
      if (!proof) return setError("Attach one proof of your authority.");
      if (proof.size > 5 * 1024 * 1024) return setError("The proof file must be 5 MB or smaller.");
    } else {
      if (!form.address.trim()) return setError("Enter your address.");
      if (!form.location_id) return setError("Select your assigned or home affected area.");
      if (!identityDocument) return setError("Upload an identity document.");
      if (identityDocument.size > 5 * 1024 * 1024) return setError("The identity document must be 5 MB or smaller.");
    }
    setSubmitting(true);
    try {
      let result;
      if (needsApproval) {
        // Applications carry a proof file, so they are sent as a form upload.
        const body = new FormData();
        ["full_name", "email", "phone", "password", "account_type", "authority_type", "organization_name", "designation_office", "jurisdiction_text", "registration_reason"]
          .forEach((key) => body.append(key, typeof form[key] === "string" ? form[key].trim() : form[key]));
        body.append("proof", proof);
        const response = await apiFetch(`${API_BASE_URL}/register`, { method: "POST", body });
        result = await response.json().catch(() => ({}));
        if (!response.ok || result.success === false) throw new Error(result.message || "Registration failed.");
      } else {
        const body = new FormData();
        ["full_name", "email", "phone", "address", "location_id", "skills", "availability", "password", "account_type"]
          .forEach((key) => body.append(key, typeof form[key] === "string" ? form[key].trim() : form[key]));
        body.append("identity_document", identityDocument);
        const response = await apiFetch(`${API_BASE_URL}/register`, { method: "POST", body });
        result = await response.json().catch(() => ({}));
        if (!response.ok || result.success === false) throw new Error(result.message || "Registration failed.");
      }
      if (result.pending) { setSuccess(result.message); setTimeout(() => navigate("/login"), 4000); return; }
      setSuccess(result.verification_pending
        ? "Registration received. Your identity document is being checked; sign in to follow your verification status."
        : result.email_sent ? "Registration successful. A confirmation email has been sent." : "Registration successful. Email notifications are not configured; you can sign in now.");
      setTimeout(() => navigate("/login"), 1800);
    } catch (err) { setError(err.message || "Registration failed."); }
    finally { setSubmitting(false); }
  }

  return <main className="registration-page">
    <header><Link to="/" className="public-brand">Relief<span>Sync</span></Link><p>Join the community helping coordinate disaster relief.</p></header>
    <section><h2>{needsApproval ? "Coordinator / NGO registration" : "Volunteer registration"}</h2><p>{needsApproval ? "Request an account. An administrator reviews every coordinator and NGO request and assigns the disasters you may work on. You can sign in once it is approved." : "Create your volunteer account. Your profile will also be added to the ReliefSync volunteer database."}</p>
      <form onSubmit={submit}>
        <label>Account type<select name="account_type" value={form.account_type} onChange={change}><option value="volunteer">Volunteer</option><option value="coordinator">Coordinator</option><option value="ngo">NGO</option></select></label>
        <label>Full name<input name="full_name" value={form.full_name} onChange={change} required autoComplete="name"/></label>
        <label>Email address<input type="email" name="email" value={form.email} onChange={change} required autoComplete="email"/></label>
        <label>Mobile number<input name="phone" value={form.phone} onChange={change} required minLength={needsApproval ? "7" : "10"} maxLength={needsApproval ? "20" : "10"} pattern={needsApproval ? undefined : "[6-9][0-9]{9}"} inputMode={needsApproval ? undefined : "numeric"} autoComplete="tel"/></label>
        {needsApproval && <>
          <label>Applying as<input name="authority_type" value={form.authority_type} onChange={change} required maxLength="100" list="authority-suggestions" placeholder="e.g. NGO, Sarpanch, Block Development Officer, Relief committee head"/><datalist id="authority-suggestions"><option value="Registered NGO / organisation"/><option value="Panchayat president / ward or village head"/><option value="Government official"/><option value="Relief committee / community group"/><option value="Independent disaster-management professional"/></datalist><small className="field-help">Type your own, or pick a suggestion.</small></label>
          <label>{form.account_type === "ngo" ? "Organisation name" : "Organisation or office"}<input name="organization_name" value={form.organization_name} onChange={change} required={form.account_type === "ngo"} maxLength="150" autoComplete="organization" placeholder={form.account_type === "coordinator" ? "Optional for an independent Coordinator" : "e.g. Seva Trust, Relief Committee"}/>{form.account_type === "coordinator" && <small className="field-help">Optional if you are applying as an independent Coordinator.</small>}</label>
          <label>Your designation <span className="field-optional">(optional)</span><input name="designation_office" value={form.designation_office} onChange={change} maxLength="200" placeholder="e.g. Sarpanch, Revenue Inspector, Project Director"/></label>
          <label>Area or disaster you will manage<input name="jurisdiction_text" value={form.jurisdiction_text} onChange={change} required maxLength="250" placeholder="e.g. Majuli, Assam - 2026 flood"/></label>
          <label>Why can you manage it?<textarea name="registration_reason" value={form.registration_reason} onChange={change} rows="3" required maxLength="1000" placeholder="Your authority or experience, in a few lines."/></label>
          <label>Proof of authority<input type="file" accept=".pdf,.jpg,.jpeg,.png,.webp,.doc,.docx" onChange={(e) => setProof(e.target.files[0] || null)} required/><small className="field-help">One file (PDF, image or Word) up to 5 MB: appointment or posting letter, ID card, letter from the DC/SDM/BDO, NGO registration certificate or panchayat resolution. Only the administrator can see it.</small></label>
        </>}
        {!needsApproval && <>
        <label>Address<input name="address" value={form.address} onChange={change} required maxLength="500" autoComplete="street-address"/></label>
        <label>Assigned / home affected area<select name="location_id" value={form.location_id} onChange={change} required><option value="">Select an affected area</option>{locations.map((l) => <option key={l.location_id} value={l.location_id}>{l.location_name}, {l.district}</option>)}</select><small className="field-help">Choose the exact affected area where you are based. Coordinator notifications follow the disaster-area assignment.</small></label>
        <label>Skills / areas of interest<textarea name="skills" value={form.skills} onChange={change} rows="3" placeholder="First aid, logistics, rescue support..."/></label>
        <label>Availability<select name="availability" value={form.availability} onChange={change}><option value="available">Available</option><option value="unavailable">Unavailable</option></select></label>
        <label>Identity document<input type="file" accept=".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png" onChange={(e) => setIdentityDocument(e.target.files[0] || null)} required/><small className="field-help">PDF, JPG or PNG up to 5 MB. Only coordinators assigned to this disaster area can review it. OCR is a reading aid, not proof that an identity document is genuine.</small></label>
        </>}
        <label>Password<div className="registration-password-row"><input type={showPassword ? "text" : "password"} name="password" value={form.password} onChange={change} minLength="8" required autoComplete="new-password"/><button type="button" className="registration-password-toggle" onClick={() => setShowPassword((visible) => !visible)} aria-label={showPassword ? "Hide password" : "Show password"} aria-pressed={showPassword}><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/>{showPassword && <path d="m3 3 18 18"/>}</svg></button></div></label>
        <label>Confirm password<div className="registration-password-row"><input type={showConfirmPassword ? "text" : "password"} name="confirmPassword" value={form.confirmPassword} onChange={change} required autoComplete="new-password"/><button type="button" className="registration-password-toggle" onClick={() => setShowConfirmPassword((visible) => !visible)} aria-label={showConfirmPassword ? "Hide confirm password" : "Show confirm password"} aria-pressed={showConfirmPassword}><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/>{showConfirmPassword && <path d="m3 3 18 18"/>}</svg></button></div></label>
        <label className="terms-label"><input type="checkbox" checked={acceptedTerms} onChange={(e) => setAcceptedTerms(e.target.checked)}/> I agree to the terms and conditions.</label>
        {error && <p className="form-error" role="alert">{error}</p>}{success && <p className="form-success" role="status">{success}</p>}
        <button type="submit" disabled={submitting}>{submitting ? "Registering..." : needsApproval ? "Submit for approval" : "Register as volunteer"}</button>
      </form>
      {needsApproval && <AdminContactCard heading="Prefer to be appointed directly?" compact />}
      <p>Already registered? <Link to="/login">Sign in</Link></p><p><Link to="/">Return to homepage</Link></p>
    </section>
  </main>;
}
