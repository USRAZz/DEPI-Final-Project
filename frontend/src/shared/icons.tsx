import type { Icon as PhosphorIcon } from '@phosphor-icons/react'
import {
  ArrowLeft,
  ArrowRight,
  ArrowUp,
  Bank,
  Buildings,
  CaretDown,
  ChartBar,
  Check,
  CheckCircle,
  Clock,
  CreditCard,
  DownloadSimple,
  Files,
  FileText,
  Gear,
  Globe,
  HourglassMedium,
  HouseSimple,
  Key,
  List,
  ListChecks,
  Lock,
  MagnifyingGlass,
  Moon,
  PenNib,
  Plus,
  Receipt,
  Scroll,
  SealCheck,
  ShieldCheck,
  Signature,
  SignOut,
  SquaresFour,
  Storefront,
  Sun,
  Tray,
  UploadSimple,
  User,
  Users,
  Wallet,
  WarningOctagon,
  X,
} from '@phosphor-icons/react'

// Phosphor icons (the set the Clay design system uses), decorative only: the text next to each one carries the meaning.
type P = { size?: number; weight?: 'regular' | 'bold' | 'fill' }

function make(Glyph: PhosphorIcon) {
  const Wrapped = ({ size = 18, weight = 'regular' }: P) => <Glyph className="icon" size={size} weight={weight} aria-hidden="true" />
  return Wrapped
}

export const ShieldIcon = make(ShieldCheck)
export const GridIcon = make(SquaresFour)
export const HomeIcon = make(HouseSimple)
export const FileIcon = make(FileText)
export const FilesIcon = make(Files)
export const CardIcon = make(CreditCard)
export const SignatureIcon = make(Signature)
export const BuildingIcon = make(Buildings)
export const StoreIcon = make(Storefront)
export const LogIcon = make(Scroll)
export const GlobeIcon = make(Globe)
export const WalletIcon = make(Wallet)
export const ClockIcon = make(Clock)
export const HourglassIcon = make(HourglassMedium)
export const AlertIcon = make(WarningOctagon)
export const LockIcon = make(Lock)
export const CheckIcon = make(Check)
export const CheckCircleIcon = make(CheckCircle)
export const SealIcon = make(SealCheck)
export const UploadIcon = make(UploadSimple)
export const DownloadIcon = make(DownloadSimple)
export const UsersIcon = make(Users)
export const UserIcon = make(User)
export const LogoutIcon = make(SignOut)
export const MenuIcon = make(List)
export const PlusIcon = make(Plus)
export const XIcon = make(X)
export const ChartIcon = make(ChartBar)
export const KeyIcon = make(Key)
export const InboxIcon = make(Tray)
export const SearchIcon = make(MagnifyingGlass)
export const MoonIcon = make(Moon)
export const SunIcon = make(Sun)
export const GearIcon = make(Gear)
export const CaretDownIcon = make(CaretDown)
export const PenIcon = make(PenNib)
export const BankIcon = make(Bank)
export const ReceiptIcon = make(Receipt)
export const ListChecksIcon = make(ListChecks)
export const SendIcon = make(ArrowUp)
/** Points "forward" in the reading direction: left in Arabic, right in English. */
export function ForwardIcon({ size = 16 }: P) {
  return (
    <>
      <span className="only-rtl"><ArrowLeft className="icon" size={size} aria-hidden="true" /></span>
      <span className="only-ltr"><ArrowRight className="icon" size={size} aria-hidden="true" /></span>
    </>
  )
}

/** The assistant's spark (Sakk's own mark for the AI, drawn in indigo). */
export function SparkIcon({ size = 18 }: P) {
  return (
    <svg className="icon" width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <path d="M12 2.5c.5 4.6 2.4 6.9 7.5 7.6-5.1.7-7 3-7.5 7.6-.5-4.6-2.4-6.9-7.5-7.6 5.1-.7 7-3 7.5-7.6Z" fill="currentColor" />
      <path d="M19 15.5c.2 2 1 3 3 3.3-2 .3-2.8 1.3-3 3.2-.2-1.9-1-2.9-3-3.2 2-.3 2.8-1.3 3-3.3Z" fill="currentColor" opacity=".7" />
    </svg>
  )
}
