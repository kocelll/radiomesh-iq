#include "crypto.hpp"
#include <stdexcept>
#ifdef _WIN32
#include <windows.h>
#include <bcrypt.h>
#else
#include <openssl/evp.h>
#include <memory>
#endif
QByteArray aesEcb(const QByteArray& key,const QByteArray& data,bool encrypt){
    if((key.size()!=16 && key.size()!=32) || data.size()%16)throw std::invalid_argument("Invalid AES block/key size");
#ifdef _WIN32
    struct Algorithm{BCRYPT_ALG_HANDLE h=nullptr;~Algorithm(){if(h)BCryptCloseAlgorithmProvider(h,0);}} a;
    if(BCryptOpenAlgorithmProvider(&a.h,BCRYPT_AES_ALGORITHM,nullptr,0)<0 || BCryptSetProperty(a.h,BCRYPT_CHAINING_MODE,reinterpret_cast<PUCHAR>(const_cast<wchar_t*>(BCRYPT_CHAIN_MODE_ECB)),sizeof(BCRYPT_CHAIN_MODE_ECB),0)<0)throw std::runtime_error("AES provider failed");
    ULONG size=0,n=0;if(BCryptGetProperty(a.h,BCRYPT_OBJECT_LENGTH,reinterpret_cast<PUCHAR>(&size),sizeof(size),&n,0)<0)throw std::runtime_error("AES allocation failed");
    QByteArray object(size,0),out(data.size(),0);
    struct Key{BCRYPT_KEY_HANDLE h=nullptr;~Key(){if(h)BCryptDestroyKey(h);}} k;
    if(BCryptGenerateSymmetricKey(a.h,&k.h,reinterpret_cast<PUCHAR>(object.data()),size,reinterpret_cast<PUCHAR>(const_cast<char*>(key.constData())),ULONG(key.size()),0)<0)throw std::runtime_error("AES key failed");
    auto operation=encrypt?BCryptEncrypt:BCryptDecrypt;
    if(operation(k.h,reinterpret_cast<PUCHAR>(const_cast<char*>(data.constData())),ULONG(data.size()),nullptr,nullptr,0,reinterpret_cast<PUCHAR>(out.data()),ULONG(out.size()),&n,0)<0 || n!=ULONG(out.size()))throw std::runtime_error("AES operation failed");
    return out;
#else
    std::unique_ptr<EVP_CIPHER_CTX,decltype(&EVP_CIPHER_CTX_free)> ctx(EVP_CIPHER_CTX_new(),EVP_CIPHER_CTX_free);
    QByteArray out(data.size()+16,0);int n=0,tail=0;
    if(!ctx || EVP_CipherInit_ex(ctx.get(),key.size()==16?EVP_aes_128_ecb():EVP_aes_256_ecb(),nullptr,reinterpret_cast<const unsigned char*>(key.constData()),nullptr,encrypt)!=1 || EVP_CIPHER_CTX_set_padding(ctx.get(),0)!=1 || EVP_CipherUpdate(ctx.get(),reinterpret_cast<unsigned char*>(out.data()),&n,reinterpret_cast<const unsigned char*>(data.constData()),int(data.size()))!=1 || EVP_CipherFinal_ex(ctx.get(),reinterpret_cast<unsigned char*>(out.data())+n,&tail)!=1)throw std::runtime_error("AES operation failed");
    out.resize(n+tail);return out;
#endif
}
QByteArray aesCtr(const QByteArray& key,QByteArray nonce,const QByteArray& data){
    if(nonce.size()!=16)throw std::invalid_argument("Invalid nonce");
    // Meshtastic increments the last four bytes as a big-endian counter.
    QByteArray counters;for(qsizetype offset=0;offset<data.size();offset+=16){counters+=nonce;for(int i=15;i>=12;--i){nonce[i]=char(quint8(nonce[i])+1);if(quint8(nonce[i]))break;}}
    auto stream=aesEcb(key,counters,true);QByteArray out=data;for(qsizetype i=0;i<out.size();++i)out[i]=char(quint8(out[i])^quint8(stream[i]));return out;
}
